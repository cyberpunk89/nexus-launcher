"""GOG without Heroic (w-201): sign in with the code GOG's login page hands
back, keep the account's owned list in a private cache, and read the games
GOG Galaxy (or an offline installer) put on this PC from the registry.

Secrets: the pasted code, the access token and the refresh token only ever
live in the token file (0600) and in the request URLs. Every network error
is rebuilt here without its URL, so none of them reaches a log, an
exception's text or the CLI's output."""

import json
import logging
import ntpath
import os
import re
import time
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

from .. import depot, net, paths, platform

log = logging.getLogger(__name__)

# GOG Galaxy's own client id and secret, the ones every third-party GOG
# client (gogdl, minigalaxy, lgogdownloader) uses. They are public and not
# a secret of this user's: GOG hands out no keys for other apps.
CLIENT_ID = '46899977096215655'
CLIENT_SECRET = '9d85c43b1482497dbbce61f6e4aa173a433796eeae2ca8c5f6129f2dc4de46d9'
REDIRECT = 'https://embed.gog.com/on_login_success?origin=client'
AUTH = 'https://auth.gog.com/auth'
TOKEN = 'https://auth.gog.com/token'
REFRESH_EARLY = 300            # seconds before expiry a token is renewed

_CODE_RE = re.compile(r'[A-Za-z0-9_-]{8,512}')


class GogError(Exception):
    """kind: 'auth' (sign in again), 'network', or 'input' (a bad paste).
    The text never carries a URL, code or token."""

    def __init__(self, message: str, kind: str = 'network'):
        super().__init__(message)
        self.kind = kind


def token_path() -> Path:
    return paths.CONFIG_DIR / 'gog' / 'token.json'


def owned_path() -> Path:
    return paths.CACHE_DIR / 'gog' / 'owned.json'


def _read(path: Path):
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def auth_url() -> str:
    """GOG's sign-in page; once signed in it lands on REDIRECT with ?code=."""
    return f"{AUTH}?" + urlencode({'client_id': CLIENT_ID, 'redirect_uri': REDIRECT,
                                   'response_type': 'code', 'layout': 'client2'})


def parse_code(text: str) -> 'str | None':
    """The code from what the user pasted: the code alone, or the whole
    address GOG's login page ended on. None for anything else (another
    site's address included)."""
    text = (text or '').strip()
    if not text:
        return None
    if '://' in text:
        try:
            parts = urlsplit(text)
        except ValueError:
            return None
        if parts.scheme != 'https' or (parts.hostname or '').lower() != 'embed.gog.com' \
                or parts.path != '/on_login_success':
            return None
        codes = parse_qs(parts.query).get('code') or []
        text = codes[0] if codes else ''
    return text if _CODE_RE.fullmatch(text) else None


def _token_request(params: dict, get, what: str) -> dict:
    """GET auth.gog.com/token (gogdl and minigalaxy ask the same way). A
    failure is re-raised as a GogError without the URL, which holds the
    code or the refresh token."""
    url = f"{TOKEN}?" + urlencode({'client_id': CLIENT_ID, 'client_secret': CLIENT_SECRET,
                                   **params})
    try:
        data = json.loads(get(url, timeout=20))
    except net.NetError as e:
        status = getattr(e, 'status', None)
        kind = 'auth' if status in (400, 401, 403) else 'network'
        raise GogError(f"{what} failed" + (f" (HTTP {status})" if status else
                                            " (no connection)"), kind) from None
    except ValueError:
        raise GogError(f"{what} failed (GOG's answer wasn't readable)") from None
    if not isinstance(data, dict) or not data.get('access_token') \
            or not data.get('refresh_token'):
        raise GogError(f"{what} failed (GOG's answer had no token)", 'auth')
    try:
        expires = float(data.get('expires_in') or 3600)
    except (TypeError, ValueError):
        expires = 3600.0
    token = {'access_token': str(data['access_token']),
             'refresh_token': str(data['refresh_token']),
             'expires_at': time.time() + expires,
             'user_id': str(data.get('user_id') or '')}
    return token


SAVE_FAILED = "Couldn't save the GOG sign-in"


def _save(path: Path, obj, message: str = SAVE_FAILED) -> None:
    """net.write_private, with a full disk or a locked folder as a GogError
    (its text without the path's contents)."""
    try:
        net.write_private(path, obj)
    except OSError:
        log.warning("gog: can't write %s", path.name)
        raise GogError(message, 'save') from None


def sign_in(text: str, *, get=None) -> dict:
    """Trade the pasted code (or GOG's redirect address) for tokens and keep
    them. {signed_in, user_id}. GogError for a bad paste (before any
    request) or a refused code."""
    get = get or net.get
    code = parse_code(text)
    if code is None:
        raise GogError("That isn't a GOG sign-in code. Copy the whole address GOG's page "
                       "ends on, or the code after code=.", 'input')
    token = _token_request({'grant_type': 'authorization_code', 'code': code,
                            'redirect_uri': REDIRECT}, get, "GOG sign-in")
    old = _read(token_path()) or {}
    if not old or str(old.get('user_id') or '') != token['user_id']:
        # Another account (or none known): its list must not show for this one,
        # even when the first sync fails.
        owned_path().unlink(missing_ok=True)
    _save(token_path(), token)
    return {'signed_in': True, 'user_id': token['user_id']}


def sign_out() -> None:
    """Forget the tokens and the owned list."""
    for path in (token_path(), owned_path()):
        try:
            path.unlink()
        except FileNotFoundError:
            pass


def _access(get) -> str:
    """A usable access token, renewed first when it's within REFRESH_EARLY
    of expiring. GogError('auth') when signed out or GOG refused."""
    token = _read(token_path())
    if not token or not token.get('refresh_token'):
        raise GogError("Not signed in to GOG", 'auth')
    try:
        expires_at = float(token.get('expires_at') or 0)
    except (TypeError, ValueError):
        expires_at = 0.0
    if token.get('access_token') and expires_at - time.time() > REFRESH_EARLY:
        return token['access_token']
    token = _token_request({'grant_type': 'refresh_token',
                            'refresh_token': token['refresh_token']}, get, "Renewing GOG sign-in")
    _save(token_path(), token)
    return token['access_token']


PRODUCTS = 'https://embed.gog.com/account/getFilteredProducts'
MAX_PAGES = 200
AUTH_AGAIN = "Sign in to GOG again"


def _page_url(slug: str) -> str:
    return f"https://www.gog.com/en/game/{slug}"


IMAGE_RE = re.compile(r'(?:https:)?(//images(?:-[0-9])?\.gog-statics\.com/[0-9a-z]+)\Z', re.ASCII)
COVER = '_glx_vertical_cover.jpg'
WIDE = '_product_card_v2_mobile_slider_639.jpg'


def _image(value) -> str | None:
    """GOG's art base URL ('//images-N.gog-statics.com/<hash>'), only from
    GOG's own image hosts; size suffixes go on at row time."""
    m = IMAGE_RE.match(value) if isinstance(value, str) else None
    return f"https:{m.group(1)}" if m else None


def _games(products) -> list[dict]:
    out = []
    for p in products if isinstance(products, list) else ():
        if not isinstance(p, dict) or not p.get('id') or not p.get('title'):
            continue
        slug = str(p.get('slug') or '')
        out.append({'id': str(p['id']), 'title': str(p['title']), 'slug': slug,
                    'url': _page_url(slug) if re.fullmatch(r'[a-z0-9_]+', slug) else None,
                    'image': _image(p.get('image'))})
    return out


def owned_cache() -> dict:
    c = _read(owned_path()) or {}
    games = c.get('games')
    return {'synced_at': c.get('synced_at'), 'games': games if isinstance(games, list) else [],
            'error': c.get('error') if isinstance(c.get('error'), dict) else None}


def sync(*, get=None) -> dict:
    """Read the account's games from GOG (every page of
    getFilteredProducts, games only) into the owned cache, and return it.
    A failure keeps the games already cached and records the error (kind
    'auth': sign in again; 'network'). GogError when not signed in."""
    get = get or net.get
    old = owned_cache()
    if not token_path().exists():
        raise GogError("Not signed in to GOG", 'auth')
    games, total, page = [], 1, 1
    try:
        access = _access(get)
        while page <= min(total, MAX_PAGES):
            try:
                raw = get(f"{PRODUCTS}?" + urlencode({'mediaType': 1, 'page': page}),
                          timeout=30, headers={'Authorization': f'Bearer {access}'})
            except net.NetError as e:
                status = getattr(e, 'status', None)
                if status in (401, 403):
                    raise GogError(AUTH_AGAIN, 'auth') from None
                raise GogError("Couldn't reach GOG" + (f" (HTTP {status})" if status else ""),
                               'network') from None
            try:
                data = json.loads(raw)
                total = int(data.get('totalPages') or 1)
            except (ValueError, TypeError, AttributeError):
                raise GogError("GOG's game list wasn't readable", 'network') from None
            games += _games(data.get('products'))
            page += 1
    except GogError as e:
        log.warning("gog: sync failed (%s)", e.kind)
        out = {**old, 'error': {'kind': e.kind,
                                'message': AUTH_AGAIN if e.kind == 'auth' else str(e),
                                'at': time.time()}}
    else:
        seen = set()
        games = [g for g in games if not (g['id'] in seen or seen.add(g['id']))]
        out = {'synced_at': time.time(), 'games': games, 'error': None}
    _save(owned_path(), out, "Couldn't save the GOG game list")
    return out


def status() -> dict:
    """{signed_in, synced_at, count, error}: the files only, no request."""
    c = owned_cache()
    return {'signed_in': bool((_read(token_path()) or {}).get('refresh_token')),
            'synced_at': c['synced_at'], 'count': len(c['games']), 'error': c['error']}


GOG_KEY = r'SOFTWARE\WOW6432Node\GOG.com'
GAMES_KEY = GOG_KEY + r'\Games'
BROKEN = "Couldn't read GOG's install list"


def _under(folder: str, rel: str) -> 'str | None':
    """`rel` (backslashes or slashes) inside `folder`; `folder` itself for
    ''. None when it would leave the folder ('..', a drive or a root)."""
    if not [p for p in re.split(r'[\\/]+', rel or '') if p and p != '.']:
        return str(Path(folder))
    try:
        return str(depot.safe_join(folder, rel))
    except depot.DepotError:
        return None


def _split_args(text: str) -> list[str]:
    """A Windows argument string as a list: spaces split, double quotes
    group (and go)."""
    return [a.replace('"', '') for a in re.findall(r'(?:[^\s"]|"[^"]*")+', text or '')]


def _play_task(folder: str, game_id: str) -> 'dict | None':
    """The primary game task from goggame-<id>.info: {exe, args, cwd}."""
    try:
        info = json.loads(Path(folder, f'goggame-{game_id}.info')
                          .read_text(encoding='utf-8-sig'))
    except (OSError, ValueError):
        return None
    tasks = [t for t in info.get('playTasks') or () if isinstance(t, dict)
             and t.get('type', 'FileTask') == 'FileTask' and t.get('path')] \
        if isinstance(info, dict) else []
    task = next((t for t in tasks if t.get('isPrimary')), None) or \
        next((t for t in tasks if t.get('category') == 'game'), None)
    exe = _under(folder, task['path']) if task else None
    if exe is None:
        return None
    return {'exe': exe, 'args': _split_args(task.get('arguments')),
            'cwd': _under(folder, task.get('workingDir') or '') or folder}


def _row(game_id: str, title: str, **kw) -> dict:
    return {'slug': f'gog-{game_id}', 'source': 'gog', 'app_name': game_id,
            'display_name': title, 'store_name': title, 'install_dir': None, 'exe': None,
            'launcher': None, 'launch_args': [], 'working_dir': None, 'installed': False,
            'disk_bytes': None, 'last_played': None, 'playtime_minutes': None,
            'cover_url': None, 'hero_url': None, 'wide_url': None, 'logo_url': None, **kw}


def _same_folder(a: str, b: str) -> bool:
    """Two Windows paths name the same folder (case, slashes and a
    trailing backslash aside). Pure: compared as Windows paths anywhere."""
    def norm(p):
        return ntpath.normcase(ntpath.normpath(p)).rstrip('\\') if p else ''
    return bool(a and b) and norm(a) == norm(b)


def _folder_gone(folder: str, isdir=None) -> bool:
    """A game's folder was removed (w-236): its drive is there and the
    folder isn't. An unplugged drive keeps the game (no root, no verdict),
    and a network path (UNC) is never probed: a dead share can stall the
    library scan for long."""
    isdir = isdir or (lambda p: os.path.isdir(platform.long_path(p)))
    p = folder.replace('/', '\\')
    if p.startswith('\\\\'):
        if p[:4] in ('\\\\?\\', '\\\\.\\') and p[5:6] == ':':
            p = p[4:]                               # \\?\C:\... is a local path
        else:
            return False                            # \\server\share, \\?\UNC\...
    drive = ntpath.splitdrive(p)[0]
    if drive and not isdir(drive + '\\'):
        return False
    return not isdir(folder if not drive else p)


def install_keys(game_id: str, folder: str, reader=None) -> list[str]:
    """The GOG registry keys (HKLM paths under GAMES_KEY) that a Nexus
    store install of `game_id` in `folder` left: GOG's script interpreter
    writes one for the game and one per DLC (dependsOn). Only keys whose
    `path` is that folder: a copy GOG Galaxy installed elsewhere is never
    touched. [] when the key can't be read."""
    game_id = str(game_id or '')
    if not game_id or not folder:
        return []
    try:
        keys = (reader or platform.reg_subkeys)(GAMES_KEY)
    except OSError:
        return []
    out = []
    for key, v in sorted((keys or {}).items()):
        if not isinstance(v, dict) or not _same_folder(v.get('path') or '', folder):
            continue
        if key == game_id or (v.get('dependsOn') or '').strip() == game_id:
            out.append(GAMES_KEY + '\\' + key)
    return out


class Gog:
    """The GOG source. `reader(path)` lists a registry key's subkeys with
    their values (platform.reg_subkeys; {} on Linux, where Heroic keeps
    GOG's installed games). `galaxy`: whether GOG Galaxy is installed
    (default: its registry key says so)."""
    name = 'gog'

    def __init__(self, reader=None, galaxy: 'bool | None' = None):
        self.reader = reader if reader is not None else platform.reg_subkeys
        self.galaxy = galaxy
        self.error: 'str | None' = None
        self.count = 0
        self._read: dict = {}               # path -> (subkeys, error): one read each

    def _keys(self, path: str) -> dict:
        if path not in self._read:
            try:
                keys, err = self.reader(path), None
            except OSError:
                log.warning("gog: can't read %s", path, exc_info=True)
                keys, err = {}, BROKEN
            self._read[path] = (keys if isinstance(keys, dict) else {}, err)
        keys, err = self._read[path]
        if err:
            self.error = err
        return keys

    def available(self) -> bool:
        return bool(self._keys(GAMES_KEY)) or token_path().exists()

    def installed(self) -> list[dict]:
        """Never raises: an entry that can't be read is skipped."""
        self.error, out = None, []
        for key, v in sorted(self._keys(GAMES_KEY).items()):
            if not isinstance(v, dict) or (v.get('dependsOn') or '').strip():
                continue                            # DLC, soundtracks
            game_id = str(v.get('gameID') or key)
            folder = v.get('path') or ''
            if not game_id.isdigit() or not folder:
                continue
            if _folder_gone(folder):
                continue                            # removed without GOG's uninstaller (w-236)
            title = v.get('gameName') or v.get('startMenu') or game_id
            task = _play_task(folder, game_id)
            if task is None:
                exe = v.get('exe') or v.get('launchCommand') or ''
                if not exe:
                    continue
                task = {'exe': exe, 'args': _split_args(v.get('launchParam')),
                        'cwd': v.get('workingDir') or folder}
            out.append(_row(game_id, title, install_dir=folder, exe=task['exe'],
                            launcher=task['exe'], launch_args=task['args'],
                            working_dir=task['cwd'], installed=True))
        self.count = len(out)
        return out

    def _has_galaxy(self) -> bool:
        if self.galaxy is not None:
            return self.galaxy
        return 'GalaxyClient' in self._keys(GOG_KEY)

    def owned(self) -> list[dict]:
        """The account's games from the owned cache (no request), as rows
        not installed. Install opens GOG Galaxy at the game, else its page
        on gog.com."""
        games = owned_cache()['games']
        if not games:
            return []
        galaxy = self._has_galaxy()
        out = []
        for g in games:
            if not isinstance(g, dict) or not str(g.get('id', '')).isdigit():
                continue
            url = f"goggalaxy://openGameView/{g['id']}" if galaxy else g.get('url')
            art = _image(g.get('image'))
            out.append(_row(str(g['id']), g.get('title') or str(g['id']),
                            install_url=url, launcher=None,
                            cover_url=art and art + COVER, wide_url=art and art + WIDE))
        return out

    def health(self) -> dict:
        err = owned_cache()['error'] if token_path().exists() else None
        message = self.error or (AUTH_AGAIN if err and err.get('kind') == 'auth'
                                 else (err or {}).get('message'))
        return {'name': self.name, 'label': 'GOG', 'ok': message is None,
                'games': self.count, 'message': message}

    def launch(self, game: dict):
        return platform.spawn_detached([game['exe'], *(game.get('launch_args') or [])],
                                       cwd=game.get('working_dir') or None)
