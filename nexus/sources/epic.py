"""Epic Games without Heroic (w-228).

Installed games: from the launcher's manifest files (one JSON `.item` per
install, Windows). Owned games: Nexus signs in to Epic itself with the code
Epic's login page shows, keeps the account's games in a private cache
(CACHE_DIR/epic/owned.json) and lists the ones not installed with Show owned.

Written from the protocol facts in the vault (Exploration - Epic Games
install flow), not from legendary's or Heroic's code (both GPL-3). Nexus
never asks api.legendary.gl: the client constants below are Epic's own
launcher client, public, and `[epic]` in config.toml can override them if Epic
rotates them.

Secrets: the pasted code, the access token and the refresh token only ever
live in the token file (0600, the shared account engine's) and in request
headers and bodies. Every error is an EpicError raised `from None`, so no
code, token or address reaches a log, an exception's text or the CLI's
output. The sign-in token file, refresh timing, owned cache, sign-out and
status are sources/account.py's; ADAPTER is Epic's half."""

import dataclasses
import json
import logging
import os
import re
import threading
import time
from base64 import b64encode
from concurrent.futures import CancelledError, ThreadPoolExecutor
from pathlib import Path
from urllib.parse import quote, urlencode

from .. import depot, net, paths, platform
from . import account, Found
from .epic_content import EpicError

log = logging.getLogger(__name__)

# Epic's own launcher client: public, the same one every third-party Epic
# client signs in with (Epic hands out no keys for other apps). Overridable
# with [epic] client_id / client_secret / user_agent / label in config.toml.
CLIENT_ID = '34a02cf8f4414e29b15921876da36f9a'
CLIENT_SECRET = 'daafbccc737745039dffe53d94fc76cf'
USER_AGENT = 'UELauncher/15.18.2-29993784+++Portal+Release-Live Windows/10.0.19041.1.256.64bit'
LABEL = 'Live'
REFRESH_EARLY = 600            # seconds before expiry a token is renewed

_CODE_RE = re.compile(r'[0-9a-f]{32}')
_PAGE_CODE_RE = re.compile(r'authorizationCode["\']?\s*[:=]\s*["\']?([0-9A-Fa-f]{32})["\']?(?![0-9A-Za-z])')


def _cfg() -> dict:
    """config.toml, read when asked (the CLI has it loaded anyway)."""
    from nexus.cli.config import load_config
    return load_config()


def client() -> dict:
    """The client constants, with any [epic] override from config.toml."""
    cfg = _cfg()
    out = {}
    for key, default in (('client_id', CLIENT_ID), ('client_secret', CLIENT_SECRET),
                         ('user_agent', USER_AGENT), ('label', LABEL)):
        out[key] = str(cfg.get(f'epic_{key}') or '').strip() or default
    return out


def auth_url() -> str:
    """Epic's sign-in page; once signed in it shows a page of JSON with the
    authorizationCode."""
    back = 'https://www.epicgames.com/id/api/redirect?' + urlencode(
        {'clientId': client()['client_id'], 'responseType': 'code'})
    return 'https://www.epicgames.com/id/login?' + urlencode({'redirectUrl': back},
                                                             quote_via=quote)


def parse_code(text: str) -> 'str | None':
    """The code from what the user pasted: the page's whole JSON, a line
    from it (authorizationCode: "..."), the code in quotes or bare. None
    for anything else (an address included). No request."""
    text = (text or '').strip() if isinstance(text, str) or text is None else ''
    if not text:
        return None
    code = None
    if text.startswith('{'):
        try:
            data = json.loads(text)
        except ValueError:
            data = None
        code = data.get('authorizationCode') if isinstance(data, dict) else None
        code = code if isinstance(code, str) else None
    elif (m := _PAGE_CODE_RE.search(text)):
        code = m.group(1)
    else:
        code = text.strip('"\' \t\r\n')
    code = (code or '').lower()
    return code if _CODE_RE.fullmatch(code) else None


BROKEN = "Couldn't read Epic's install list (the launcher may have changed its format)"


def default_manifests() -> Path | None:
    root = os.environ.get('ProgramData') or os.environ.get('PROGRAMDATA')
    return Path(root, 'Epic', 'EpicGamesLauncher', 'Data', 'Manifests') if root else None


def launch_url(item: dict) -> str:
    return ('com.epicgames.launcher://apps/'
            f"{item['CatalogNamespace']}%3A{item['CatalogItemId']}%3A{item['AppName']}"
            '?action=launch&silent=true')


def _int(v) -> int | None:
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def _game(item: dict) -> dict | None:
    """The library entry for one manifest, or None for DLC and unfinished
    installs. KeyError/TypeError when a required field is missing."""
    app = item['AppName']
    if item.get('bIsIncompleteInstall') or (item.get('MainGameAppName') or app) != app:
        return None
    folder = item['InstallLocation']
    exe = item.get('LaunchExecutable')
    return {
        'slug': f'epic-{app}',
        'source': 'epic',
        'app_name': app,
        'display_name': item.get('DisplayName') or app,
        'install_dir': folder,
        'exe': str(Path(folder, exe)) if exe else None,
        'launcher': launch_url(item),
        'installed': True,
        'disk_bytes': _int(item.get('InstallSize')),
        'last_played': None,
        'playtime_minutes': None,
        'cover_url': None,
        'hero_url': None,
        'wide_url': None,
        'logo_url': None,
    }


OAUTH = 'https://account-public-service-prod03.ol.epicgames.com/account/api/oauth'
TOKEN = OAUTH + '/token'


CORRECTIVE = "Finish the step Epic asks for on epicgames.com, then sign in again"
BUSY = "Epic is busy; try again in a few minutes"
CANCELLED = "Stopped: an earlier request failed"
BACKOFF = (2, 6, 15)           # seconds waited before each retry of an HTTP 429
_sleep = time.sleep
# Pieces of Epic's errorCode that mean "this sign-in or code is no good".
_AUTH_CODES = ('invalid_refresh_token', 'invalid_grant', 'code_not_found',
               'invalid_account_credentials', 'invalid_token', 'token_verification',
               'authentication_failed', 'unauthorized')


def _error_code(e) -> str:
    """Epic's errorCode from a failed request's reply ('' when none)."""
    try:
        data = json.loads(getattr(e, 'body', None) or b'')
    except ValueError:
        return ''
    return str(data.get('errorCode') or '') if isinstance(data, dict) else ''


def _failure(e, what: str, refused: str) -> EpicError:
    """A NetError as an EpicError without the address, the reply's text or
    the continuation link. `refused`: the kind for an HTTP 400 that names no
    known code (a token call: the code was refused, 'auth')."""
    status = getattr(e, 'status', None)
    code = _error_code(e)
    if 'corrective_action_required' in code:
        return EpicError(CORRECTIVE, 'auth')
    if status == 429:
        return EpicError(BUSY, 'network')
    if status in (401, 403) or any(c in code for c in _AUTH_CODES):
        kind = 'auth'
    else:
        kind = refused if status == 400 else 'network'
    return EpicError(f"{what} failed" + (f" (HTTP {status})" if status else " (no connection)"),
                     kind)


def _http(get, url: str, *, data: 'bytes | None' = None, headers: 'dict | None' = None,
          timeout: float = 20, what: str = "Epic request", refused: str = 'network',
          stop: 'threading.Event | None' = None) -> bytes:
    """One request: a GET through `get` (net.get's shape), or a POST of
    `data` (net.post for the real thing; `get(url, data=...)` for a test's
    stand-in). HTTP 429 is retried after BACKOFF. `stop`: set by another
    request that failed for good: this one gives up at once (CANCELLED). A failure is an EpicError
    without the address."""
    headers = {'User-Agent': client()['user_agent'], **(headers or {})}
    for wait in (*BACKOFF, None):
        if stop is not None and stop.is_set():
            raise EpicError(CANCELLED, 'network')
        try:
            if data is None:
                return get(url, timeout=timeout, headers=headers)
            if get is net.get:
                return net.post(url, data, headers, timeout, secret=True, limit=1 << 20)
            return get(url, data=data, headers=headers, timeout=timeout)
        except net.NetError as e:
            if getattr(e, 'status', None) != 429 or wait is None:
                raise _failure(e, what, refused) from None
        log.info("epic: busy, retrying in %ss", wait)
        _sleep(wait)


def _token_request(params: dict, get, what: str) -> dict:
    """POST Epic's token endpoint (basic auth with the client, eg1 tokens).
    The code and the refresh token travel in the body only."""
    c = client()
    basic = b64encode(f"{c['client_id']}:{c['client_secret']}".encode()).decode()
    body = urlencode({**params, 'token_type': 'eg1'}).encode()
    raw = _http(get, TOKEN, data=body, timeout=20, what=what, refused='auth', headers={
        'Authorization': f'Basic {basic}', 'Content-Type': 'application/x-www-form-urlencoded'})
    try:
        data = json.loads(raw)
    except ValueError:
        raise EpicError(f"{what} failed (Epic's answer wasn't readable)") from None
    if not isinstance(data, dict) or not data.get('access_token') \
            or not data.get('refresh_token'):
        raise EpicError(f"{what} failed (Epic's answer had no token)", 'auth')
    now = time.time()
    token = {'access_token': str(data['access_token']),
             'refresh_token': str(data['refresh_token']),
             'expires_at': now + _seconds(data.get('expires_in'), 14400),
             'account_id': str(data.get('account_id') or ''),
             'display_name': str(data.get('displayName') or '')}
    if data.get('refresh_expires') is not None:
        token['refresh_expires_at'] = now + _seconds(data.get('refresh_expires'), 0)
    return token


def _seconds(value, default: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return float(default)


LAUNCHER = 'https://launcher-public-service-prod06.ol.epicgames.com/launcher/api/public'
CATALOG = 'https://catalog-public-service-prod06.ol.epicgames.com/catalog/api/shared/namespace'
SKIP_NAMESPACE = 'ue'          # Unreal Engine Marketplace assets, not games
THREADS = 8
_ID = re.compile(r'[A-Za-z0-9_-]{1,64}')
_APP = re.compile(r'[A-Za-z0-9_.-]{1,64}')
_TALL = ('DieselGameBoxTall', 'OfferImageTall', 'Thumbnail')
_WIDE = ('DieselGameBox', 'OfferImageWide', 'DieselStoreFrontWide')


def catalog_dir() -> Path:
    return paths.CACHE_DIR / 'epic' / 'catalog'


def _json(raw: bytes, what: str):
    try:
        return json.loads(raw)
    except ValueError:
        raise EpicError(f"{what} wasn't readable") from None


def _assets(access: str, get) -> list[dict]:
    """The apps the account can download: Windows builds on the Live label,
    one entry per AppName, as {app, ns, item, build}. Namespace 'ue' and
    entries with an odd id are left out."""
    url = f"{LAUNCHER}/assets/Windows?" + urlencode({'label': client()['label']})
    data = _json(_http(get, url, headers={'Authorization': f'Bearer {access}'}, timeout=30,
                       what="Reading your Epic games"), "Epic's game list")
    out, seen = [], set()
    for a in data if isinstance(data, list) else ():
        if not isinstance(a, dict):
            continue
        app, ns, item = (str(a.get(k) or '') for k in ('appName', 'namespace', 'catalogItemId'))
        if not (_APP.fullmatch(app) and _ID.fullmatch(ns) and _ID.fullmatch(item)) \
                or ns == SKIP_NAMESPACE or app in seen:
            continue
        seen.add(app)
        out.append({'app': app, 'ns': ns, 'item': item, 'build': str(a.get('buildVersion') or '')})
    return out


def _art(images, kinds) -> 'str | None':
    """The first https image of the wanted types, in order of preference."""
    images = [i for i in images if isinstance(i, dict) and isinstance(i.get('url'), str)
              and i['url'].startswith('https://')] if isinstance(images, list) else []
    for kind in kinds:
        for i in images:
            if i.get('type') == kind:
                return i['url']
    return None


def _attr(item: dict, name: str) -> str:
    a = (item.get('customAttributes') or {}).get(name)
    return str(a.get('value') or '') if isinstance(a, dict) else ''


def _catalog_record(rec) -> dict:
    """What the library keeps of one catalog item. {'missing': True} when
    Epic's catalog doesn't know it."""
    if not isinstance(rec, dict) or not rec.get('title'):
        return {'missing': True}
    cats = [str(c.get('path')) for c in rec.get('categories') or () if isinstance(c, dict)]
    base = rec.get('mainGameItem')
    out = {'title': str(rec['title']), 'dlc': bool(base)}
    if base:                                  # the game a DLC belongs to ('' when Epic gives no id)
        out['main'] = str(base.get('id') or '') if isinstance(base, dict) else ''
    return {**out, 'mods': 'mods' in cats, 'folder': _attr(rec, 'FolderName'),
            'offline': _attr(rec, 'CanRunOffline').lower() == 'true',
            'ot': _attr(rec, 'OwnershipToken').lower() == 'true',
            'third_party': _attr(rec, 'ThirdPartyManagedApp'),
            'cover': _art(rec.get('keyImages'), _TALL), 'wide': _art(rec.get('keyImages'), _WIDE)}


def _catalog_item(access: str, get, ns: str, item: str,
                  stop: 'threading.Event | None' = None) -> dict:
    """One item's catalog record: from CACHE_DIR/epic/catalog, else asked
    once and kept (an unknown item too)."""
    path = catalog_dir() / f'{item}.json'
    cached = account.read(path)
    if cached is not None and (cached.get('missing') or 'title' in cached) \
            and not (cached.get('dlc') and 'main' not in cached):   # an older record: ask again
        return cached
    url = f"{CATALOG}/{ns}/bulk/items?" + urlencode(
        {'id': item, 'includeDLCDetails': 'true', 'includeMainGameDetails': 'true',
         'country': 'US', 'locale': 'en'})
    data = _json(_http(get, url, headers={'Authorization': f'Bearer {access}'}, timeout=30,
                       what="Reading Epic's catalog", stop=stop), "Epic's catalog")
    rec = _catalog_record(data.get(item) if isinstance(data, dict) else None)
    net.save_json(path, rec)
    return rec


class _Games(list):
    """The owned games, with `extra` keys the sync keeps in the owned cache."""
    extra: dict = {}


def _fetch_owned(access: str, get) -> list[dict]:
    """The account's games: the assets list joined with the catalog (8
    threads, one request per item not seen before). DLC and mods are left
    out; a third-party-managed game (EA app, Ubisoft Connect) is flagged in
    `third_party`. EpicError when Epic can't be reached or refuses; the
    items already read stay cached for the next try."""
    assets = _assets(access, get)
    stop, first = threading.Event(), []

    def one(a):
        try:
            return _catalog_item(access, get, a['ns'], a['item'], stop)
        except EpicError as e:
            if not stop.is_set():                   # the first real failure ends the sync
                first.append(e)
                stop.set()
            elif e.kind == 'auth' and first and first[0].kind != 'auth':
                first[0] = e
            raise
    with ThreadPoolExecutor(THREADS) as pool:
        futures = [pool.submit(one, a) for a in assets]
        records = []
        for f in futures:
            try:
                records.append(f.result())
            except (EpicError, CancelledError):
                records.append(None)
                for g in futures:
                    g.cancel()                      # the ones that haven't started
    if first:
        raise first[0]
    if None in records:
        raise EpicError(CANCELLED, 'network')
    games, dlc = _Games(), []
    for a, rec in zip(assets, records):
        if rec.get('dlc') and not rec.get('missing') and not rec.get('mods') and rec.get('main'):
            dlc.append({'id': a['item'], 'name': rec['title'], 'main': rec['main'],
                        'app': a['app'], 'ns': a['ns']})
        if rec.get('missing') or rec.get('dlc') or rec.get('mods'):
            continue
        games.append({'id': a['app'], 'title': rec['title'], 'app': a['app'], 'ns': a['ns'],
                      'item': a['item'], 'build': a['build'], 'folder': rec['folder'],
                      'offline': rec['offline'], 'ot': rec['ot'],
                      'third_party': rec['third_party'], 'cover': rec['cover'],
                      'wide': rec['wide']})
    games.extra = {'dlc': dlc}                      # the DLC you own, kept in the owned cache
    return games


class _Adapter:
    """Epic on the account engine (sources/account.py). The engine calls
    these directly; REFRESH_EARLY is read at call time."""
    name, label, error = 'epic', 'Epic Games', EpicError
    PROMPT = "Paste the page Epic showed after sign-in (or its authorizationCode): "
    BAD_CODE = ("That isn't an Epic sign-in code. Copy the whole page Epic shows after "
                "you sign in, or the 32-character code after authorizationCode.")

    @property
    def REFRESH_EARLY(self) -> int:
        return REFRESH_EARLY

    @staticmethod
    def auth_url() -> str:
        return auth_url()

    @staticmethod
    def parse_code(text: str):
        return parse_code(text)

    @staticmethod
    def exchange(code: str, get) -> dict:
        return _token_request({'grant_type': 'authorization_code', 'code': code}, get,
                              "Epic sign-in")

    @staticmethod
    def refresh(token: dict, get) -> dict:
        new = _token_request({'grant_type': 'refresh_token',
                              'refresh_token': token['refresh_token']}, get,
                             "Renewing Epic sign-in")
        for key in ('account_id', 'display_name'):      # a renewal may leave them out
            new[key] = new[key] or str(token.get(key) or '')
        return new

    @staticmethod
    def fetch_owned(access: str, get) -> list[dict]:
        return _fetch_owned(access, get)

    @staticmethod
    def who(token: dict) -> str:
        return str(token.get('account_id') or '')


ADAPTER = _Adapter()


def _install_url(title: str, ns: str, item: str, app: str, egl: bool) -> str:
    if egl and re.fullmatch(r'\w+', ns, re.ASCII) and re.fullmatch(r'\w+', item, re.ASCII) \
            and _APP.fullmatch(app):
        return f"com.epicgames.launcher://apps/{ns}%3A{item}%3A{app}?action=install"
    return 'https://store.epicgames.com/browse?' + urlencode({'q': title}, quote_via=quote)


def _row(g: dict, **kw) -> dict:
    """A library row for an owned game from the cache."""
    return {'slug': f"epic-{g['id']}", 'source': 'epic', 'app_name': str(g['id']),
            'display_name': g['title'], 'store_name': g['title'], 'install_dir': None,
            'exe': None, 'launcher': None, 'launch_args': [], 'working_dir': None,
            'installed': False, 'disk_bytes': None, 'last_played': None,
            'playtime_minutes': None, 'cover_url': g.get('cover'), 'hero_url': None,
            'wide_url': g.get('wide'), 'logo_url': None,
            'epic': {'ns': str(g.get('ns') or ''), 'item': str(g.get('item') or ''),
                     'app': str(g.get('app') or g['id']), 'folder': str(g.get('folder') or ''),
                     'offline': bool(g.get('offline')), 'ot': bool(g.get('ot')),
                     'third_party': str(g.get('third_party') or '')}, **kw}



# --- launch (w-232) -------------------------------------------------------------
# A Nexus-installed Epic game gets Epic's sign-in on its own command line, the
# way Epic's launcher starts it: a single-use exchange code fetched by the
# session tracker (cli/sunshine.cmd_track_session) just before the game
# starts. The code is never in nexus-cli's argv, launch.sh, a log, the
# registry or an error; only the game's process (and the bash/umu chain that
# execs it) carries it.

EXCHANGE = OAUTH + '/exchange'
OWNERSHIP = ('https://ecommerceintegration-public-service-ecomprod02.ol.epicgames.com'
             '/ecommerceintegration/api/public/platforms/EPIC/identities/{}/ownershipToken')
_XCODE = re.compile(r'[A-Za-z0-9_-]{8,128}')
SIGN_IN_AGAIN = "Sign in to Epic Games again"
NEEDS_ONLINE = "Epic can't be reached, and this game needs it to start"


def _launch_ids(entry: dict) -> tuple:
    """(app, ns, item, its `epic` registry record); EpicError 'input' when
    the entry isn't an Epic install of ours."""
    rec = entry.get('epic') if isinstance(entry.get('epic'), dict) else {}
    app, ns, item = (str(x or '') for x in (entry.get('store_id'), rec.get('ns'), rec.get('item')))
    if not _APP.fullmatch(app) or (ns and not _ID.fullmatch(ns)) \
            or (item and not _ID.fullmatch(item)):
        raise EpicError("That isn't an Epic game Nexus installed", 'input')
    return app, ns, item, rec


def ovt_path(entry: dict) -> tuple:
    """(where the ownership token file goes, the path the game is given):
    inside the game's prefix (C:\\nexus\\epic, which the game can read), or on
    the Windows edition under the cache's private run folder."""
    _, ns, item, _ = _launch_ids(entry)
    name = f"{ns}{item}.ovt"
    if entry.get('wine_prefix'):
        return (Path(entry['wine_prefix']) / 'drive_c' / 'nexus' / 'epic' / name,
                'C:\\nexus\\epic\\' + name)
    path = paths.CACHE_DIR / 'run' / 'epic' / name
    return path, str(path)


def _write_secret(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        path.parent.chmod(0o700)
    except OSError:
        pass
    net.write_atomic(path, data, mode=0o600)
    platform.keep_private(path)


def _exchange_code(access: str, get) -> str:
    raw = _http(get, EXCHANGE, headers={'Authorization': f'bearer {access}'},
                what="Epic's sign-in for the game", refused='auth')
    try:
        code = str(json.loads(raw).get('code') or '')
    except (ValueError, AttributeError):
        code = ''
    if not _XCODE.fullmatch(code):
        raise EpicError("Epic's sign-in for the game failed (no code in the answer)", 'auth')
    return code


STALE_OVT_S = 12 * 3600          # an ownership token file older than this is a leftover


def _sweep_ovt(entry: dict) -> None:
    """Token files a run that was killed (SIGKILL, power) left behind: this
    game's own and any older than STALE_OVT_S, everywhere (an adopted game's
    prefix may be Heroic's, shared with other games that may be running)."""
    try:
        path, _ = ovt_path(entry)
        old = time.time() - STALE_OVT_S
        for f in path.parent.glob('*.ovt'):
            if f == path or f.stat().st_mtime < old:
                f.unlink(missing_ok=True)
    except (EpicError, OSError):
        pass


def launch_args(entry: dict, get=None, *, auth: bool = True, say=None) -> list:
    """The arguments a Nexus-installed Epic game is started with (after the
    exe): the manifest's own, then Epic's sign-in (a fresh exchange code,
    asked for now), the app, the account and the locale; with an ownership
    token file when the game wants one. Offline (no code) when Epic can't be
    reached or the sign-in has lapsed and the game can run offline; else
    EpicError ('auth': sign in again; 'network'). `auth=False` (a debug run
    whose log records the command line) asks for no code. `say(line)` hears
    what happened, never a secret."""
    say = say or (lambda line: None)
    get = get or net.get
    app, ns, item, rec = _launch_ids(entry)
    _sweep_ovt(entry)
    token = account.read(account.token_path('epic')) or {}
    head = [str(a) for a in rec.get('args') or [] if isinstance(a, str)]
    tail = ['-epicapp=' + app, '-epicenv=Prod', '-EpicPortal']
    if token.get('display_name'):
        tail.append(f"-epicusername={token['display_name']}")
    if token.get('account_id'):
        tail.append(f"-epicuserid={token['account_id']}")
    tail.append('-epiclocale=' + str(entry.get('store_lang') or 'en-US'))
    if ns:
        tail.append('-epicsandboxid=' + ns)
    offline = ['-AUTH_LOGIN=unused', '-AUTH_PASSWORD=', '-AUTH_TYPE=exchangecode']
    if not auth:
        say("Epic: started without its sign-in (this run logs the command line)")
        return [*head, *offline, *tail]
    try:
        access = account.access(ADAPTER, get)
        code = _exchange_code(access, get)
    except EpicError as e:
        if rec.get('offline'):
            say("Epic: offline (" + ("not signed in" if e.kind == 'auth'
                                     else "Epic couldn't be reached") + ")")
            return [*head, *offline, *tail]
        if e.kind == 'auth':
            raise EpicError(SIGN_IN_AGAIN, 'auth') from None
        raise EpicError(NEEDS_ONLINE, 'network') from None
    args = [*head, '-AUTH_LOGIN=unused', f'-AUTH_PASSWORD={code}', '-AUTH_TYPE=exchangecode',
            *tail]
    if rec.get('ot') and ns and item and token.get('account_id'):
        acct = str(token['account_id'])
        if not _ID.fullmatch(acct):
            raise EpicError(SIGN_IN_AGAIN, 'auth')
        body = urlencode({'nsCatalogItemId': f'{ns}:{item}'}).encode()
        data = _http(get, OWNERSHIP.format(acct), data=body,
                     what="Epic's ownership check", refused='auth', headers={
                         'Authorization': f'bearer {access}',
                         'Content-Type': 'application/x-www-form-urlencoded'})
        path, shown = ovt_path(entry)
        try:
            _write_secret(path, data)
        except OSError:
            raise EpicError("Couldn't keep Epic's ownership token for the game", 'save') from None
        args.append('-epicovt=' + shown)
    say("Epic: signed in for this run")
    return args


def launch_done(entry: dict) -> None:
    """After the game: its ownership token file goes."""
    try:
        ovt_path(entry)[0].unlink(missing_ok=True)
    except (EpicError, OSError):
        pass


# --- games Heroic installed (w-233) ----------------------------------------------
# Read from Heroic's own files, which are plain JSON: legendary's
# installed.json (one record per installed app), Heroic's per-game config
# (the prefix and the Proton build) and, when installed.json has no launch
# parameters, the manifest legendary kept. Nothing is changed in any of them.

def _json_file(path: Path):
    try:
        return json.loads(path.read_text(encoding='utf-8-sig'))
    except (OSError, ValueError):
        return None


def _prefix_in(folder) -> 'Path | None':
    """The prefix inside Heroic's winePrefix folder: Proton keeps it in pfx/,
    Wine in the folder itself."""
    for cand in (Path(folder) / 'pfx', Path(folder)):
        if (cand / 'drive_c').is_dir():
            return cand
    return None


def _heroic_manifest_args(cfg: Path, app: str) -> tuple:
    """The launch command of the manifest legendary kept for `app`, split;
    () when there is none or it can't be read."""
    import shlex
    from .epic_content import launch_command, load
    folder = cfg / 'legendaryConfig' / 'legendary' / 'manifests'
    try:
        for path in sorted(folder.glob(f'{app}*')):
            if path.stem == app or path.stem.startswith(app + '_'):
                return tuple(shlex.split(launch_command(load(path.read_bytes(), {}))))
    except (OSError, ValueError, EpicError):
        log.warning("epic: unreadable Heroic manifest for %s", app)
    return ()


def _heroic_found(cfg: Path, app: str, rec) -> 'Found | None':
    import shlex
    if (not isinstance(rec, dict) or not _APP.fullmatch(app) or rec.get('is_dlc')
            or str(rec.get('platform') or 'Windows').lower() != 'windows'):
        return None
    folder = Path(str(rec['install_path']))
    exe = depot.safe_join(folder, str(rec['executable']).replace('\\', '/'))
    if not (folder.is_dir() and exe.is_file()):
        return None
    conf = _json_file(cfg / 'GamesConfig' / f'{app}.json')
    inner = conf.get(app) if isinstance(conf, dict) else None
    inner = inner if isinstance(inner, dict) else {}
    prefix = _prefix_in(inner['winePrefix']) if isinstance(inner.get('winePrefix'), str) \
        and inner['winePrefix'] else None
    wine = inner.get('wineVersion') if isinstance(inner.get('wineVersion'), dict) else {}
    proton = Path(str(wine['bin'])).parent.name if wine.get('type') == 'proton' \
        and wine.get('bin') else None
    params = rec.get('launch_parameters')
    args = tuple(shlex.split(params)) if isinstance(params, str) else _heroic_manifest_args(cfg, app)
    return Found(app=app, title=str(rec.get('title') or app), exe=exe, install_dir=folder,
                 prefix=prefix, proton=proton or None, build=str(rec.get('version') or ''),
                 args=args, by='heroic')


def heroic_installs(heroic_cfg) -> list:
    """The Epic games Heroic has installed that exist on disk, as Found
    (Windows builds only, no DLC); a record or file that can't be read is
    skipped and logged."""
    from nexus import steamlib
    rows = steamlib._heroic_installed(Path(heroic_cfg), 'legendary') or {}
    out = []
    for app, rec in sorted(rows.items()):
        try:
            found = _heroic_found(Path(heroic_cfg), str(app), rec)
        except (OSError, ValueError, KeyError, TypeError, AttributeError, depot.DepotError):
            log.warning("epic: skipping Heroic's record of %s", str(app)[:40])
            continue
        if found:
            out.append(found)
    return out


def default_dat() -> Path | None:
    root = os.environ.get('ProgramData') or os.environ.get('PROGRAMDATA')
    return Path(root, 'Epic', 'UnrealEngineLauncher', 'LauncherInstalled.dat') if root else None


def _egl_found(item: dict) -> 'Found | None':
    """One *.item manifest as Found, or None (DLC, unfinished, no program).
    KeyError/TypeError/ValueError when a required field is missing or odd."""
    import shlex
    app = str(item['AppName'])
    if (not _APP.fullmatch(app) or item.get('bIsIncompleteInstall')
            or (item.get('MainGameAppName') or app) != app or not item.get('LaunchExecutable')):
        return None
    folder = Path(str(item['InstallLocation']))
    exe = depot.safe_join(folder, str(item['LaunchExecutable']).replace('\\', '/'))
    if not (folder.is_dir() and exe.is_file()):
        return None
    args = tuple(a.strip('"') for a in shlex.split(str(item.get('LaunchCommand') or ''),
                                                    posix=False))
    return Found(app=app, title=str(item.get('DisplayName') or app), exe=exe, install_dir=folder,
                 build=str(item.get('AppVersionString') or ''), args=args, by='egl',
                 extra={'epic': {'ns': str(item.get('CatalogNamespace') or ''),
                                 'item': str(item.get('CatalogItemId') or '')}})


def egl_installs(manifests=None, dat=None) -> 'tuple | None':
    """(found, listed) of the Epic Games Launcher's own installs: `found`
    the games whose *.item manifest is complete, whose program exists and
    that LauncherInstalled.dat lists (a leftover manifest is not an
    install), `listed` every app that file names. None when the launcher's
    folder or that file can't be read: nothing is adopted or forgotten.
    Nothing here is written."""
    manifests = Path(manifests) if manifests is not None else default_manifests()
    dat = Path(dat) if dat is not None else default_dat()
    if manifests is None or dat is None or not manifests.is_dir():
        return None
    try:
        rows = json.loads(dat.read_text(encoding='utf-8-sig'))['InstallationList']
        listed = {str(r['AppName']) for r in rows if isinstance(r, dict) and r.get('AppName')}
        files = sorted(manifests.glob('*.item'))
    except (OSError, ValueError, KeyError, TypeError):
        return None
    out, seen = [], set()
    for path in files:
        try:
            found = _egl_found(json.loads(path.read_text(encoding='utf-8-sig')))
        except (OSError, ValueError, KeyError, TypeError, AttributeError, depot.DepotError):
            log.warning("epic: skipping an unreadable manifest of the launcher")
            continue
        if found and found.app in listed and found.app not in seen:
            seen.add(found.app)
            out.append(found)
    return out, listed


def _owned_found(found: list) -> list:
    """The games of your library among `found`, with Epic's registry keys."""
    owned = {str(g.get('id')): g for g in account.owned_cache(ADAPTER)['games']
             if isinstance(g, dict)}
    out = []
    for f in found:
        g = owned.get(f.app)
        if g is None or g.get('third_party'):
            continue
        out.append(dataclasses.replace(f, title=str(g.get('title') or f.title), extra={'epic': {
            'ns': str(g.get('ns') or ''), 'item': str(g.get('item') or ''),
            'args': list(f.args), 'offline': bool(g.get('offline')),
            'ot': bool(g.get('ot'))}}))
    return out


def adoptable() -> 'tuple | None':
    """(found, listed) for cli/adopt.py: `found` the games of your library
    that another launcher has installed and that are on disk, as Found with
    Epic's registry keys; `listed` every app that launcher names (an adopted
    game is forgotten only when it is no longer listed, not when its folder
    is missing or its record odd). Linux: Heroic's (installed.json).
    Windows edition: the Epic Games Launcher's (egl_installs). None when
    the record can't be read (no such launcher): nothing is adopted,
    refreshed or forgotten."""
    from nexus import features, steamlib
    if not features.has('proton'):
        got = egl_installs()
        return None if got is None else (_owned_found(got[0]), got[1])
    cfg = steamlib.find_heroic_config() if features.has('heroic') else None
    rows = steamlib._heroic_installed(cfg, 'legendary') if cfg is not None else None
    if rows is None:
        return None
    return _owned_found(heroic_installs(cfg)), {str(a) for a in rows}


class Epic:
    name = 'epic'

    def __init__(self, manifests: Path | None = None):
        self.manifests = manifests if manifests is not None else default_manifests()
        self.error: str | None = None
        self.count = 0

    def _egl(self) -> bool:
        """The Epic Games Launcher is installed (its manifest folder is there)."""
        return self.manifests is not None and self.manifests.is_dir()

    def available(self) -> bool:
        return self._egl() or account.token_path('epic').exists()

    def installed(self) -> list[dict]:
        """Never raises: a manifest that can't be read is skipped, logged and
        reported through health()."""
        self.error, games, seen = None, [], set()
        if not self._egl():
            return []                               # signed in, no launcher (Linux)
        try:
            files = sorted(self.manifests.glob('*.item'))
        except OSError:
            log.exception("epic: can't list %s", self.manifests)
            self.error = BROKEN
            return []
        for f in files:
            try:
                g = _game(json.loads(f.read_text(encoding='utf-8-sig')))
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                log.warning("epic: unreadable manifest %s", f.name, exc_info=True)
                self.error = BROKEN
                continue
            if g is None:
                continue
            # The same game twice (a leftover manifest) shows once; paths
            # compare without regard to case or slash direction.
            key = str(g['install_dir']).replace('\\', '/').rstrip('/').casefold()
            if key not in seen:
                seen.add(key)
                games.append(g)
        self.count = len(games)
        return games

    def owned(self) -> list[dict]:
        """The account's games from the owned cache (no request), as rows
        not installed. Install opens the launcher at the game (Windows, when
        the launcher is installed), else Epic's store page."""
        if not account.token_path('epic').exists():   # signed out
            return []
        egl = self._egl()
        out = []
        for g in account.owned_cache(ADAPTER)['games']:
            if not isinstance(g, dict) or not _APP.fullmatch(str(g.get('id', ''))) \
                    or not g.get('title'):
                continue
            ns, item, app = (str(g.get(k) or '') for k in ('ns', 'item', 'app'))
            out.append(_row(g, install_url=_install_url(g['title'], ns, item, app, egl)))
        return out

    def health(self) -> dict:
        err = account.owned_cache(ADAPTER)['error'] if account.token_path('epic').exists() \
            else None
        message = self.error or (account.auth_again(ADAPTER) if err and err.get('kind') == 'auth'
                                 else (err or {}).get('message'))
        return {'name': self.name, 'label': 'Epic Games', 'ok': message is None,
                'games': self.count, 'message': message}
