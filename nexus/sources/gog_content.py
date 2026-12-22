"""GOG's content system (w-205): the builds, manifests and depots of a game,
turned into depot.Manifests for the store-neutral engine (nexus/depot.py),
plus the signed addresses its chunks are fetched from. This is GOG's
unofficial API (the one Galaxy and gogdl speak): every address and key name
it uses is in this file.

Secrets: the bearer token goes only to content-system.gog.com and
api.gog.com, in a header. A secure link's parameters hold a token and the
signed URLs built from them are credentials: they exist in memory only, are
requested with net's `secret=True` and never reach a log, an exception or
argv. Every error raised here is a GogError rebuilt without any address."""

import json
import logging
import re
import string
import threading
import time
import functools
import zlib
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from .. import depot, net
from . import gog
from .gog import GogError

log = logging.getLogger(__name__)

ERROR = GogError                # what the store-neutral CLI (storeinstall.py) catches

CONTENT = 'https://content-system.gog.com'
META = 'https://gog-cdn-fastly.gog.com/content-system/v2/meta'
DEPS_META = 'https://gog-cdn-fastly.gog.com/content-system/v2/dependencies/meta'
API = 'https://api.gog.com'
RENEW_LEFT = 3600               # seconds a signed link must still have, else it is renewed
RENEW_GAP = 60                  # but not again within this many seconds
MANIFEST_MAX = 64 << 20         # bytes a manifest may inflate to
AUTH_HOSTS = ('content-system.gog.com', 'api.gog.com')   # the only hosts that see the token

_ID = re.compile(r'\d{1,20}')
_HASH = re.compile(r'[0-9a-f]{32}')


def _pid(value) -> str:
    text = str(value or '')
    if not _ID.fullmatch(text):
        raise GogError("That isn't a GOG product id", 'input')
    return text


def _net_error(what: str, e: net.NetError) -> GogError:
    """`e` as a GogError that names the status only (net's own text can
    carry an address)."""
    code = getattr(e, 'status', None)
    kind = 'auth' if code in (401, 403) else 'missing' if code == 404 else 'network'
    err = GogError(f"{what} failed" + (f" (HTTP {code})" if code else " (no connection)"), kind)
    err.status = code               # depot.run reads 401/403/404 as final, not as a retry
    return err


def _bytes(get, url: str, what: str, *, auth: bool = False, secret: bool = False,
           limit: int = 8 << 20) -> bytes:
    """GET `url`. Only an `auth` call to a GOG API host carries the token."""
    headers = None
    if auth:
        if urlsplit(url).hostname not in AUTH_HOSTS:
            raise GogError(f"{what} failed", 'network')
        headers = {'Authorization': f'Bearer {gog._access(get)}'}
    try:
        return get(url, timeout=30, headers=headers, limit=limit, secret=secret)
    except net.NetError as e:
        raise _net_error(what, e) from None


def _json(raw: bytes, what: str):
    try:
        return json.loads(raw)
    except (ValueError, RecursionError):
        raise GogError(f"{what}: GOG's answer wasn't readable", 'manifest') from None


def _shaped(fn):
    """fn with any wrong-shape surprise in GOG's JSON (a number where a list
    was, a list where a name was) as a GogError('manifest')."""
    @functools.wraps(fn)
    def run(*a, **kw):
        try:
            return fn(*a, **kw)
        except (TypeError, KeyError, AttributeError, IndexError, ValueError,
                RecursionError):
            raise GogError("GOG's answer wasn't what GOG sends", 'manifest') from None
    return run


def builds(pid, os: str = 'windows', *, get=None) -> list:
    """The build records GOG lists for `pid` on `os` ([] when it has none,
    as on Linux for most games)."""
    get = get or net.get
    pid = _pid(pid)
    url = f"{CONTENT}/products/{pid}/os/{os}/builds?generation=2"
    try:
        raw = _bytes(get, url, "GOG's build list", auth=True)
    except GogError as e:
        if e.kind == 'missing':
            return []
        raise
    data = _json(raw, "GOG's build list")
    items = data.get('items') if isinstance(data, dict) else None
    return [i for i in items if isinstance(i, dict)] if isinstance(items, list) else []


def pick_build(items: list, build_id=None) -> 'dict | None':
    """The newest public generation 2 build, or the one with `build_id`
    (generation 2 only: the old format isn't supported)."""
    gen2 = [i for i in items if isinstance(i, dict) and i.get('generation') == 2
            and i.get('build_id')]
    if build_id is not None:
        return next((i for i in gen2 if str(i.get('build_id')) == str(build_id)), None)
    public = [i for i in gen2 if not i.get('branch')]
    return max(public, key=lambda i: str(i.get('date_published') or ''), default=None)


@_shaped
def latest(pid, os: str = 'windows', *, lang: str = 'en-US', get=None) -> 'dict | None':
    """The newest public build the store has for `pid` as {build, version}:
    the build list and nothing else (no manifests, no signed address), which
    is all an update check needs. None when there is none we can install.
    On 'linux' the answer is the installer's version (it is the build)."""
    if os == 'linux':
        inst = native_installer(pid, lang, get=get)
        return {'build': inst['version'], 'version': inst['version']} if inst else None
    item = pick_build(builds(pid, os, get=get))
    if item is None:
        return None
    return {'build': str(item['build_id']), 'version': str(item.get('version_name') or '')}


def _meta_url(ref, deps: bool) -> str:
    """The address of manifest `ref`: a 32-hex hash (GOG's meta folders) or
    a full address on GOG's own CDN."""
    ref = ref if isinstance(ref, str) else ''
    if _HASH.fullmatch(ref):
        return f"{DEPS_META if deps else META}/{ref[:2]}/{ref[2:4]}/{ref}"
    parts = urlsplit(ref) if ref.startswith('https://') else None
    host = (parts.hostname or '') if parts else ''
    if parts and (host == 'gog.com' or host.endswith('.gog.com')) and '@' not in parts.netloc:
        return ref
    raise GogError("A manifest address from GOG wasn't one it uses", 'manifest')


def _inflate(raw: bytes) -> bytes:
    """A manifest's JSON text: zlib-packed, or plain. Capped, so a small
    answer can't swell to gigabytes."""
    if raw.lstrip()[:1] in (b'{', b'['):
        return raw
    d = zlib.decompressobj()
    try:
        out = d.decompress(raw, MANIFEST_MAX + 1)
    except zlib.error:
        raise GogError("A GOG manifest couldn't be unpacked", 'manifest') from None
    if len(out) > MANIFEST_MAX or d.unconsumed_tail:
        raise GogError("A GOG manifest is larger than any real one", 'manifest')
    return out


def manifest(url_or_hash, *, get=None, deps: bool = False) -> dict:
    """A manifest from GOG's CDN (build, depot, dependencies): no token, the
    address is public."""
    get = get or net.get
    raw = _bytes(get, _meta_url(url_or_hash, deps), "A GOG manifest", limit=MANIFEST_MAX)
    data = _json(_inflate(raw), "A GOG manifest")
    if not isinstance(data, dict):
        raise GogError("A GOG manifest wasn't what GOG sends", 'manifest')
    return data


def _bad_build() -> GogError:
    return GogError("GOG's build description wasn't what GOG sends", 'manifest')


@_shaped
def depots(build: dict, lang: str = 'en-US', bitness: str = '64') -> tuple:
    """The depots of a build manifest to install: the base product's (not
    DLC), those for every language ('*') and for `lang`, falling back to
    en-US when the game has no depot for `lang`; of a 32/64-bit pair the
    one for `bitness`. GOG's own depots (isGogDepot) stay; the offline
    installer's depot is not among them. -> (list, the language used)."""
    base = build.get('baseProductId') if isinstance(build, dict) else None
    listed = build.get('depots') if isinstance(build, dict) else None
    if not base or not isinstance(listed, list):
        raise _bad_build()
    mine = [d for d in listed if isinstance(d, dict) and d.get('productId') == base]
    for d in mine:
        if not (isinstance(d.get('manifest'), str) and isinstance(d.get('size'), int)
                and isinstance(d.get('languages'), list)):
            raise _bad_build()

    used, chosen = _choose(mine, lang, bitness)
    if not chosen:
        raise _bad_build()
    return chosen, used


def _choose(mine: list, lang: str, bitness: str) -> tuple:
    """(language used, depots) out of one product's depots: those for every
    language ('*') and for `lang`, falling back to en-US when none is for
    `lang`; of a 32/64-bit pair the one for `bitness`."""
    def has(d, code):
        return code.casefold() in (str(x).casefold() for x in d['languages'])

    used = lang
    if not any(has(d, lang) for d in mine) and any(not has(d, '*') for d in mine):
        used = 'en-US'
    chosen = [d for d in mine if has(d, '*') or has(d, used)]
    tagged = [d for d in chosen if isinstance(d.get('osBitness'), list) and d['osBitness']]
    fits = [d for d in tagged if str(bitness) in map(str, d['osBitness'])]
    if fits:                                        # a 32-bit-only game still installs
        chosen = [d for d in chosen if d not in tagged or d in fits]
    return used, chosen


def dlc_depots(build: dict, dlc_id: str, lang: str = 'en-US', bitness: str = '64') -> list:
    """The depots of DLC product `dlc_id` in a build manifest, chosen like
    the game's (`depots`). [] when the build has none for it (an unlock-only
    DLC) or they aren't what GOG sends: one odd DLC never stops the game."""
    listed = build.get('depots') if isinstance(build, dict) else None
    mine = [d for d in listed or () if isinstance(d, dict) and str(d.get('productId')) == dlc_id
            and isinstance(d.get('manifest'), str) and isinstance(d.get('size'), int)
            and not isinstance(d.get('size'), bool) and isinstance(d.get('languages'), list)]
    return _choose(mine, lang, bitness)[1] if mine else []


@dataclass(frozen=True)
class Content:
    """What a build installs: the game's files, and the files GOG flags as
    support (redistributables), which are not part of the game folder."""
    game: depot.Manifest
    support: depot.Manifest


def _num(value) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise GogError("A GOG manifest had a size that makes no sense", 'manifest')
    return value


def _chunk(c) -> depot.Chunk:
    if not isinstance(c, dict) or not isinstance(c.get('compressedMd5'), str):
        raise GogError("A GOG manifest had a chunk that makes no sense", 'manifest')
    md5 = c.get('md5')
    return depot.Chunk(c['compressedMd5'], _num(c.get('size')), _num(c.get('compressedSize')),
                       md5=md5 if isinstance(md5, str) else None, cmd5=c['compressedMd5'])


def _item(item: dict, sfc: 'depot.Chunk | None') -> tuple:
    """(depot.Entry, its Chunks) of one manifest item; None for a kind that
    isn't known."""
    kind = item.get('type')
    path = item.get('path')
    if kind not in ('DepotFile', 'DepotDirectory', 'DepotLink') or not isinstance(path, str):
        return None, ()
    try:
        rel = depot.safe_join('x', path).relative_to('x').as_posix()
    except depot.DepotError:
        raise GogError("A GOG manifest had a path that leaves the game's folder",
                       'manifest') from None
    if kind == 'DepotDirectory':
        return depot.Entry(rel, 'dir'), ()
    if kind == 'DepotLink':
        target = item.get('target')
        if not isinstance(target, str):
            raise GogError("A GOG manifest had a link that makes no sense", 'manifest')
        return depot.Entry(rel, 'link', target=target), ()
    flags = item.get('flags') if isinstance(item.get('flags'), list) else []
    md5, sha = item.get('md5'), item.get('sha256')
    extra = dict(md5=md5 if isinstance(md5, str) else None,
                 sha256=sha if isinstance(sha, str) else None, exec='executable' in flags)
    ref = item.get('sfcRef')
    if isinstance(ref, dict):                         # cut from the container's one chunk
        if sfc is None:
            raise GogError("A GOG manifest points into a container it doesn't have", 'manifest')
        size, skip = _num(ref.get('size')), _num(ref.get('offset'))
        return (depot.Entry(rel, size=size, parts=(depot.Part(sfc.key, 0, size, skip=skip),),
                            **extra), (sfc,))
    chunks, parts, offset = [], [], 0
    for raw in item.get('chunks') or ():
        c = _chunk(raw)
        chunks.append(c)
        parts.append(depot.Part(c.key, offset, c.size))
        offset += c.size
    return depot.Entry(rel, size=offset, parts=tuple(parts), **extra), tuple(chunks)


@_shaped
def entries(depot_jsons: list, build_id: str) -> Content:
    """The depot manifests of a build (as GOG sends them, in the order of the
    build's depots) as the game's and the support files' depot.Manifests.
    Paths are '/' paths inside the folder; a file written by two depots
    (or spelt two ways) is the later depot's. Files cut from a depot's
    small-files container read it as one shared chunk."""
    found = {}                                        # casefolded path -> (Entry, Chunks, support)
    for js in depot_jsons:
        body = js.get('depot') if isinstance(js, dict) else None
        items = body.get('items') if isinstance(body, dict) else None
        if not isinstance(items, list):
            raise GogError("A GOG depot manifest wasn't what GOG sends", 'manifest')
        box = body.get('smallFilesContainer')
        sfc_chunks = box.get('chunks') if isinstance(box, dict) else None
        if isinstance(sfc_chunks, list) and len(sfc_chunks) > 1:
            raise GogError("A GOG depot has a small-files container in several chunks, "
                           "which Nexus doesn't read", 'unsupported')
        sfc = _chunk(sfc_chunks[0]) if isinstance(sfc_chunks, list) and sfc_chunks else None
        for item in items:
            entry, chunks = _item(item, sfc) if isinstance(item, dict) else (None, ())
            if entry is not None:
                flags = item.get('flags') if isinstance(item.get('flags'), list) else []
                key = entry.path.casefold()
                found.pop(key, None)                  # the later depot wins, and goes last
                found[key] = (entry, chunks, 'support' in flags)
    sets = {False: ([], {}), True: ([], {})}
    for entry, chunks, support in found.values():
        sets[support][0].append(entry)
        sets[support][1].update((c.key, c) for c in chunks)
    return Content(*(depot.Manifest(str(build_id), tuple(sets[s][0]), sets[s][1])
                     for s in (False, True)))


def _near(expires, now: float) -> bool:
    return expires is not None and expires - now < RENEW_LEFT


class Link:
    """The signed addresses GOG serves a product's chunks from ('secure': one
    game's /products/<id>/secure_link; 'open': the shared dependencies
    store). It renews itself: when under an hour of the signature is left,
    and once after a 401/403. The parameters hold a token and the URLs
    built from them are credentials, so they live only in memory: never
    repr'd, logged or put in an error. Threads share one."""

    def __init__(self, kind: str, pid=None, *, get, now=time.time):
        if kind not in ('secure', 'open'):
            raise ValueError(kind)
        self.kind = kind
        self._pid = _pid(pid) if kind == 'secure' else None
        self._get, self._now = get, now
        self._lock = threading.Lock()
        self._gen = 0                       # counts renewals, so a burst of 403s renews once
        self._fails: dict = {}              # endpoint -> failures in a row
        self._retry_at = 0.0                # no timed renewal before this (after a failed one)
        self._short = False                 # renewed, and the new one is short-lived too
        self._eps, self._expires = [], None
        self._load()

    def __repr__(self) -> str:
        return f"<gog_content.Link {self.kind}>"

    def names(self) -> list:
        """The endpoints in the order they are tried."""
        return [e['name'] for e in self._eps]

    def _load(self) -> None:
        if self.kind == 'secure':
            url = f"{CONTENT}/products/{self._pid}/secure_link?_version=2&generation=2&path=/"
        else:
            url = f"{CONTENT}/open_link?_version=2&generation=2&path=/dependencies/store/"
        data = _json(_bytes(self._get, url, "GOG's download address", auth=True, limit=1 << 20),
                     "GOG's download address")
        urls = data.get('urls') if isinstance(data, dict) else None
        eps = []
        for u in urls if isinstance(urls, list) else ():
            ep = _endpoint(u)
            if ep:
                eps.append(ep)
        if not eps:
            raise GogError("GOG gave no place to download from", 'network')
        eps.sort(key=lambda e: (e['fallback'], -e['priority']))
        stamps = [e['expires'] for e in eps if e['expires'] is not None]
        self._eps, self._expires = eps, min(stamps, default=None)
        self._fails = {}

    def _reload(self) -> None:
        """New addresses (the lock is held)."""
        self._load()
        self._gen += 1
        self._short = _near(self._expires, self._now())

    def _pick(self) -> tuple:
        with self._lock:
            now = self._now()
            if not self._short and _near(self._expires, now) and now >= self._retry_at:
                try:
                    self._reload()
                except GogError:                # the links we have still work for now
                    self._retry_at = now + RENEW_GAP
            live = [e for e in self._eps if self._fails.get(e['name'], 0) < e['max_fails']]
            if not live:                                    # every one failed: start over
                self._fails.clear()
                live = self._eps
            return self._gen, live[0]

    def _renew(self, seen: int) -> None:
        with self._lock:
            if self._gen == seen:                           # not renewed meanwhile
                self._reload()

    def _count(self, ep: dict, failed: bool) -> None:
        with self._lock:
            self._fails[ep['name']] = self._fails.get(ep['name'], 0) + 1 if failed else 0

    def fetch(self, key: str, limit: int) -> bytes:
        """Chunk `key` (its compressedMd5), at most `limit` bytes. What
        escapes from the request is net's secret=True error (host and
        status only), so depot.run reads its 401/403/404 as it should."""
        if not _HASH.fullmatch(key or ''):
            raise GogError("A GOG chunk had an id that makes no sense", 'manifest')
        tail = f"/{key[:2]}/{key[2:4]}/{key}"
        renewed = False
        while True:
            gen, ep = self._pick()
            params = dict(ep['params'])
            if 'path' in params:
                params['path'] = params['path'].rstrip('/') + tail
                url = ep['format'].format_map(params)
            else:
                url = ep['format'].format_map(params) + tail
            try:
                data = self._get(url, timeout=60, secret=True, limit=limit)
            except net.NetError as e:
                if getattr(e, 'status', None) in (401, 403):
                    if renewed:
                        raise
                    renewed = True
                    self._renew(gen)
                    continue
                self._count(ep, True)
                raise
            self._count(ep, False)
            return data


def _endpoint(u) -> 'dict | None':
    """One of secure_link's urls as {name, format, params, ...}; None when
    it can't be used (not generation 2, or a format that needs a parameter
    it wasn't given)."""
    if not isinstance(u, dict) or not isinstance(u.get('url_format'), str):
        return None
    params = u.get('parameters') if isinstance(u.get('parameters'), dict) else {}
    gens = u.get('supports_generation')
    if isinstance(gens, list) and 2 not in gens:
        return None
    try:
        parsed = [(f, spec, conv) for _, f, spec, conv
                  in string.Formatter().parse(u['url_format']) if f is not None]
    except ValueError:
        return None
    if any(spec or conv for _, spec, conv in parsed):
        return None
    fields = [f for f, _, _ in parsed]
    if any(not re.fullmatch(r'\w+', f) or f not in params for f in fields):
        return None
    try:
        stamp = int(float(params.get('expires_at')))
    except (TypeError, ValueError, OverflowError):
        stamp = None
    return {'name': str(u.get('endpoint_name') or 'cdn'), 'format': u['url_format'],
            'params': {k: str(v) for k, v in params.items()},
            'priority': u['priority'] if isinstance(u.get('priority'), int) else 0,
            'max_fails': u['max_fails'] if isinstance(u.get('max_fails'), int) else 10,
            'fallback': bool(u.get('fallback_only')),
            'expires': stamp}


@_shaped
def dependencies(names, *, script: bool = False, get=None) -> list:
    """GOG's shared dependencies (DirectX, Visual C++ ...) a build lists by
    name, from GOG's dependency repository, plus the Install Script
    Interpreter (ISI) when the build has an install script. Unknown names
    are skipped. [{id, name, exe, args, in_game, size, csize, manifest}]:
    `in_game` for the ones that stay with the game (the interpreter), else a
    redistributable that is run once. Their files: fetcher(deps=True)."""
    get = get or net.get
    head = _json(_bytes(get, f"{CONTENT}/dependencies/repository?generation=2",
                        "GOG's dependency list"), "GOG's dependency list")
    ref = head.get('repository_manifest') if isinstance(head, dict) else None
    listed = manifest(ref, get=get).get('depots')
    if not isinstance(listed, list):
        raise GogError("GOG's dependency list wasn't what GOG sends", 'manifest')
    want = {str(n) for n in names or ()} | ({'ISI'} if script else set())
    out = []
    for d in listed:
        if not isinstance(d, dict) or not isinstance(d.get('dependencyId'), str) \
                or d['dependencyId'] not in want:
            continue
        run = d.get('executable') if isinstance(d.get('executable'), dict) else {}
        if not isinstance(d.get('manifest'), str):
            continue
        out.append({'id': d['dependencyId'],
                    'name': str(d.get('readableName') or d['dependencyId']),
                    'exe': str(run.get('path') or ''), 'args': str(run.get('arguments') or ''),
                    'in_game': bool(d.get('internal')), 'size': _num(d.get('size')),
                    'csize': _num(d.get('compressedSize')), 'manifest': d['manifest']})
    return out


def _downloads(pid: str, get) -> list:
    """The installer records of `pid` as GOG lists them (the signed
    download addresses are asked for later, one file at a time)."""
    data = _json(_bytes(get, f"{API}/products/{pid}?expand=downloads", "GOG's download list",
                        auth=True), "GOG's download list")
    downloads = data.get('downloads') if isinstance(data, dict) else None
    installers = downloads.get('installers') if isinstance(downloads, dict) else None
    return [i for i in installers if isinstance(i, dict)] if isinstance(installers, list) else []


@_shaped
def linux_installer(pid, lang: str = 'en', *, get=None) -> 'dict | None':
    """The Linux installer GOG offers for `pid` in `lang` ('en', 'de' ...):
    {version, total_size, files: [{id, size}]}, or None. Sizes only: the
    signed download address is asked for when the download starts."""
    get = get or net.get
    pid = _pid(pid)
    for i in _downloads(pid, get):
        if i.get('os') == 'linux' and i.get('language') == lang \
                and isinstance(i.get('files'), list):
            files = [{'id': str(f.get('id')), 'size': _num(f.get('size'))}
                     for f in i['files'] if isinstance(f, dict)]
            return {'version': str(i.get('version') or ''), 'total_size': _num(i.get('total_size')),
                    'files': files}
    return None


def native_installer(pid, lang: str = 'en-US', *, get=None) -> 'dict | None':
    """linux_installer for the language code of `lang` (en-US -> en), else
    in English."""
    get = get or net.get
    code = str(lang or 'en').split('-')[0].lower()
    got = linux_installer(pid, code, get=get)
    if got is None and code != 'en':
        got = linux_installer(pid, 'en', get=get)
    return got


def one_file(installer: dict) -> dict:
    """The one file of `installer` ({id, size}); GogError('unsupported') for
    an installer GOG ships in several parts (Nexus doesn't join them)."""
    files = installer.get('files') or []
    if len(files) != 1:
        raise GogError("That Linux installer comes in several parts, which Nexus can't "
                       "install yet", 'unsupported')
    return files[0]


@dataclass(frozen=True)
class InstallerLink:
    """A signed address for one installer file and the md5 GOG gives it
    (None when it gave none). The address is a credential: it is never in
    the repr, a log or an error."""
    url: str = field(repr=False)
    md5: 'str | None' = None

    def __repr__(self) -> str:
        return "<gog_content.InstallerLink>"

    __str__ = __repr__


_FILE_MD5 = re.compile(r'<file\b[^>]*?\smd5="([0-9a-fA-F]{32})"')


def _https(url) -> bool:
    parts = urlsplit(url) if isinstance(url, str) else None
    return bool(parts and parts.scheme == 'https' and parts.hostname and '@' not in parts.netloc)


@_shaped
def installer_link(pid, file_id: str, *, get=None) -> InstallerLink:
    """The signed address of installer file `file_id` of `pid`, found the way
    GOG's own tools do: the file's `downlink` (an api.gog.com address, the
    only one that sees the token) answers with the signed `downlink` and a
    `checksum` address, whose XML names the file's md5. In memory only."""
    get = get or net.get
    pid = _pid(pid)
    link = next((f.get('downlink') for i in _downloads(pid, get)
                 if i.get('os') == 'linux' and isinstance(i.get('files'), list)
                 for f in i['files'] if isinstance(f, dict) and str(f.get('id')) == str(file_id)),
                None)
    if link is None:
        raise GogError("GOG doesn't list that installer file", 'missing')
    parts = urlsplit(link) if isinstance(link, str) else None
    if not (parts and parts.scheme == 'https' and parts.hostname == 'api.gog.com'
            and '@' not in parts.netloc):
        raise GogError("GOG's download address wasn't one it uses", 'manifest')
    data = _json(_bytes(get, link, "GOG's installer address", auth=True, secret=True,
                        limit=1 << 20), "GOG's installer address")
    signed = data.get('downlink') if isinstance(data, dict) else None
    if not _https(signed):
        raise GogError("GOG's installer address wasn't what GOG sends", 'manifest')
    md5, sum_url = None, data.get('checksum')
    if _https(sum_url):
        try:
            found = _FILE_MD5.search(_bytes(get, sum_url, "GOG's installer checksum",
                                            secret=True, limit=1 << 20).decode('utf-8', 'replace'))
        except GogError:
            found = None                    # the archive's own checksums are the safety net
        md5 = found.group(1).lower() if found else None
    return InstallerLink(signed, md5)


def download_installer(pid, file_id: str, dest, progress=None, *, get=None) -> int:
    """Download installer file `file_id` to `dest`, resuming a cut transfer
    from its part file; its md5 is checked when GOG gave one. Returns bytes.
    GogError (no address in it) when it can't."""
    link = installer_link(pid, file_id, get=get)
    try:
        return net.download(link.url, Path(dest), progress, timeout=60, resume=True, secret=True,
                            expect_md5=link.md5)
    except net.NetError as e:
        if 'checksum' in str(e):
            raise GogError("The installer didn't match GOG's checksum", 'hash') from None
        raise _net_error("The installer download", e) from None


def fetcher(pid=None, *, deps: bool = False, get=None):
    """`fetch(chunk) -> bytes` for depot.run: the game's chunks (`pid`) or
    GOG's shared dependency chunks (`deps`). Asks for its signed address
    now, so a game you don't own fails before anything downloads; thread-safe;
    renews, and moves to the next CDN, by itself (see Link)."""
    link = Link('open' if deps else 'secure', None if deps else pid, get=get or net.get)

    def fetch(chunk: depot.Chunk) -> bytes:
        return link.fetch(chunk.key, chunk.csize)
    return fetch


@dataclass(frozen=True)
class Resolved:
    """What installing a GOG game would take, found without a signed
    address: `game` goes into the game's folder (install_dir inside the
    install base), `support` and `dependencies` are run by the installer;
    `download` is the bytes to fetch (compressed) for `game`, `size` what it
    takes on disk."""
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
    temp_exe: str = ''
    download: int = 0
    size: int = 0
    dlc: tuple = ()                     # the build's other products: ({'id', 'name'}, ...)
    dlc_depots: tuple = ()              # their depots: ({'id', 'depots', 'size', 'download'}, ...)


def _dlc_products(products, pid: str) -> tuple:
    """The products of a build manifest that aren't the base game."""
    out = []
    for p in products:
        if not isinstance(p, dict) or isinstance(p.get('productId'), bool):
            continue
        i = str(p.get('productId') or '')
        if i.isdigit() and i != pid and p.get('name'):
            out.append({'id': i, 'name': str(p['name'])})
    return tuple(out)


def _dlc_depot_sets(build: dict, products, pid: str, lang: str) -> tuple:
    """What each DLC product of a build downloads, from the build's depot
    list alone (no manifest is read): ({'id', 'depots', 'size' (on disk),
    'download' (compressed)}, ...), the ones with a depot only."""
    out = []
    for p in _dlc_products(products, pid):
        chosen = dlc_depots(build, p['id'], lang)
        if chosen:
            out.append({'id': p['id'], 'depots': chosen,
                        'size': sum(d['size'] for d in chosen),
                        'download': sum(d['compressedSize'] for d in chosen
                                        if isinstance(d.get('compressedSize'), int))})
    return tuple(out)


def owned_dlc(pid, resolved=None) -> list:
    """The DLC of `pid` you own, [{'id', 'name'}]: the build's other products
    (`resolved.dlc`) that are in the owned id list the last sync kept. Best
    effort: no build, no list or anything odd gives [] (nothing raised)."""
    try:
        dlc = getattr(resolved, 'dlc', None)
        ids = gog.owned_cache().get('owned_ids')
        if not isinstance(dlc, (tuple, list)) or not isinstance(ids, list):
            return []
        mine = set(map(str, ids))
        return [{'id': str(d['id']), 'name': str(d['name'])} for d in dlc
                if isinstance(d, dict) and str(d.get('id')) in mine and d.get('name')]
    except Exception:                                   # noqa: BLE001 - a hint, never a failure
        return []


def _owned_title(pid: str) -> str:
    """The game's title from the owned list, or GogError: not signed in
    ('auth'), or not in the library ('not-owned')."""
    if not gog.status()['signed_in']:
        raise GogError("Not signed in to GOG", 'auth')
    for g in gog.owned_cache()['games']:
        if isinstance(g, dict) and str(g.get('id')) == pid:
            return str(g.get('title') or pid)
    raise GogError("That game isn't in your GOG library (nexus-cli --store-sync gog reads it again)",
                   'not-owned')


def owned_title(pid) -> str:
    """The title of `pid` in your library; GogError('auth') when not signed
    in, ('not-owned') when it isn't yours."""
    return _owned_title(_pid(pid))


@_shaped
def resolve(pid, *, lang: str = 'en-US', os: str = 'windows', build_id=None, get=None) -> Resolved:
    """Everything the install of `pid` needs to know, with no signed address
    asked for: the build (the newest public one, or `build_id`), its depots
    for `lang` as manifests, and its dependencies."""
    get = get or net.get
    pid = _pid(pid)
    title = _owned_title(pid)
    items = builds(pid, os, get=get)
    item = pick_build(items, build_id)
    if item is None:
        if items:
            raise GogError("GOG only has that build in its old format, which Nexus can't install",
                           'unsupported')
        raise GogError(f"GOG has no {os} build of that game", 'missing')
    build = manifest(item.get('link'), get=get)
    chosen, used = depots(build, lang)
    content = entries([manifest(d['manifest'], get=get) for d in chosen], item['build_id'])
    script = bool(build.get('scriptInterpreter'))
    names = build.get('dependencies') if isinstance(build.get('dependencies'), list) else []
    products = build.get('products') if isinstance(build.get('products'), list) else []
    mine = next((p for p in products if isinstance(p, dict)
                 and str(p.get('productId')) == pid), {})
    install_dir = build.get('installDirectory')
    return Resolved(
        pid=pid, title=title, build=str(item['build_id']),
        version=str(item.get('version_name') or ''), lang=used,
        install_dir=install_dir if isinstance(install_dir, str) and install_dir else title,
        game=content.game, support=content.support,
        dependencies=dependencies(names, script=script, get=get), script=script,
        temp_exe=str(mine.get('temp_executable') or ''),
        download=sum(c.csize for c in content.game.chunks.values()),
        size=sum(e.size for e in content.game.entries if e.kind == 'file'),
        dlc=_dlc_products(products, pid), dlc_depots=_dlc_depot_sets(build, products, pid, used))


def redist_manifest(dep: dict, *, get=None) -> depot.Manifest:
    """The files of one dependency from `dependencies()` (a redistributable,
    or the script interpreter) as a depot.Manifest, from GOG's dependency
    store. Public: no token."""
    return entries([manifest(dep['manifest'], deps=True, get=get)], dep['manifest']).game


# The language names the install script interpreter takes (/Language=).
_ISI_LANG = {'en': 'English', 'de': 'German', 'fr': 'French', 'es': 'Spanish', 'it': 'Italian',
             'pl': 'Polish', 'ru': 'Russian', 'pt': 'Portuguese', 'tr': 'Turkish',
             'cs': 'Czech', 'ja': 'Japanese', 'ko': 'Korean', 'zh': 'Chinese'}


def isi_args(pid, *, build, version, lang: str, game_win: str, support_win: str) -> list:
    """The install script interpreter's command line for one game: silent, into
    `game_win`, with its product, build, version and language. Windows paths
    inside the prefix; `lang` the language code installed (en-US)."""
    name = _ISI_LANG.get(str(lang or 'en').split('-')[0].lower(), 'English')
    return ['/VERYSILENT', f'/DIR={game_win}', f'/ProductId={pid}', f'/buildId={build}',
            f'/versionName={version}', f'/Language={name}', f'/LANG={name}',
            f'/supportDir={support_win}', '/galaxyclient', '/nodesktopshortcut']


def setup_steps(r: Resolved, *, game_win: str, support_win: str, lang: str) -> list:
    """What runs after the files are in place, in order, as [{name, dep, exe,
    args}]: the install script interpreter for a game with an install script
    (it makes the registry keys, the shortcuts, the runtimes), else the
    build's own temporary setup, if it has one. `exe` is relative to the
    dependency's folder (`dep` = its id) or, with dep None, to the game's
    folder. `game_win` and `support_win` are Windows paths inside the
    prefix; `lang` the language code installed (en-US)."""
    if r.script:
        isi = next((d for d in r.dependencies if d['id'] == 'ISI' and d['exe']), None)
        if isi is None:
            return []
        return [{'name': 'ISI', 'dep': 'ISI', 'exe': isi['exe'],
                 'args': isi_args(r.pid, build=r.build, version=r.version, lang=lang,
                                  game_win=game_win, support_win=support_win)}]
    if r.temp_exe:
        return [{'name': 'setup', 'dep': None, 'exe': r.temp_exe, 'args': []}]
    return []


def dlc_setup_steps(r: Resolved, d, *, game_win: str, support_win: str, lang: str) -> list:
    """The install script interpreter for one installed DLC (`d`, a
    DlcContent), like the game's own step but for the DLC's product id: it
    writes the DLC's registry key. Only for a game with an install script
    and a DLC that came with support files (its script)."""
    if not r.script or not d.support.entries:
        return []
    isi = next((x for x in r.dependencies if x['id'] == 'ISI' and x['exe']), None)
    if isi is None:
        return []
    return [{'name': f'ISI {d.id}', 'dep': 'ISI', 'exe': isi['exe'],
             'args': isi_args(d.id, build=r.build, version=r.version, lang=lang,
                              game_win=game_win, support_win=support_win)}]


def launch_exe(r: Resolved, game_root) -> 'Path | None':
    """The game's main program under `game_root`, from the goggame-<id>.info
    the build carries; None when it names none that exists."""
    task = gog._play_task(str(game_root), r.pid)
    exe = Path(task['exe']) if task else None
    return exe if exe is not None and exe.is_file() else None


def dlc_stub(pid, *, get=None):
    """What `owned_dlc` needs of a build when only the Linux version is
    wanted (no Windows depots are read): an object with the newest Windows
    build's other products as `dlc`. None when GOG has no such build or
    can't be asked. Two requests, nothing signed."""
    from types import SimpleNamespace
    get = get or net.get
    try:
        pid = _pid(pid)
        item = pick_build(builds(pid, 'windows', get=get))
        if item is None:
            return None
        build = manifest(item.get('link'), get=get)
        products = build.get('products') if isinstance(build.get('products'), list) else []
        return SimpleNamespace(dlc=_dlc_products(products, pid))
    except (GogError, AttributeError, TypeError):
        return None


def dlc_listing(r: Resolved, owned: list) -> list:
    """The owned DLC of build `r` as the install sheet and Manage show them:
    [{'id', 'name', 'size', 'download', 'need', 'state'}], from the build's
    depot list (nothing more is asked of GOG). `state`: 'ok', or 'none' for
    a DLC with no files to fetch (an unlock). `need` is the room it takes."""
    sets = {d['id']: d for d in r.dlc_depots}
    out = []
    for d in owned:
        got = sets.get(str(d['id']))
        out.append({'id': str(d['id']), 'name': str(d['name']),
                    'size': got['size'] if got else 0,
                    'download': got['download'] if got else 0,
                    'need': got['size'] if got else 0, 'state': 'ok' if got else 'none'})
    return out


def dlc_content(r: Resolved, ids, *, owned=None, get=None) -> tuple:
    """(content, failed) for the DLC `ids` of build `r`: `content` is
    {id: DlcContent}, each DLC's depot manifests as the game's and the
    support depot.Manifests with a fetcher on the DLC's own signed address
    (asked for now, so a DLC you don't own fails before anything downloads);
    `failed` is {id: why} for the ones GOG wouldn't give (one never stops
    the others). An id with no depot in `r` is left out of both. GogError
    only when the sign-in is gone. `owned` is for Epic's shape; unused."""
    from . import DlcContent
    get = get or net.get
    names = {d['id']: d['name'] for d in r.dlc}
    sets = {d['id']: d for d in r.dlc_depots}
    out, failed = {}, {}
    for i in ids:
        i, got = str(i), sets.get(str(i))
        if got is None:
            continue
        try:
            content = entries([manifest(d['manifest'], get=get) for d in got['depots']],
                              f"{r.build}-{i}")
            out[i] = DlcContent(i, names.get(i, i), content.game, content.support,
                                fetcher(i, get=get), i, r.version)
        except GogError as e:
            if e.kind == 'auth':
                raise
            failed[i] = str(e)
    return out, failed


def dlc_fetcher(rec: dict, *, get=None):
    """`fetch(chunk)` for a DLC installed earlier (verify, repair, update),
    from its saved record: its `ref` is the DLC's own product id."""
    return fetcher(str(rec.get('ref') or rec['id']), get=get)


def native_dlc_listing(owned: list, lang: str = 'en-US', *, get=None) -> list:
    """The owned DLC with a Linux installer, the way `dlc_listing` shows the
    Windows ones: each DLC is a product of its own, with its own installer
    (one request each). `state` is 'platform' when GOG has no Linux
    installer (or one in several parts) for it. `size` and `download` are
    the installer's; `need` twice that, as for a game."""
    from concurrent.futures import ThreadPoolExecutor
    get = get or net.get

    def one(d):
        row = {'id': str(d['id']), 'name': str(d['name']), 'size': 0, 'download': 0, 'need': 0,
               'state': 'platform'}
        try:
            inst = native_installer(row['id'], lang, get=get)
            file = one_file(inst) if inst else None
        except GogError as e:
            if e.kind in ('auth', 'network'):
                raise
            return row
        if file:
            row.update(size=file['size'], download=file['size'], need=2 * file['size'],
                       state='ok', version=inst['version'])
        return row
    with ThreadPoolExecutor(min(8, max(1, len(owned)))) as pool:
        return list(pool.map(one, owned))
