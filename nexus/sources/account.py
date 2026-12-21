"""Store accounts Nexus signs in to itself (w-227): the store-neutral half.

The engine keeps the token file (CONFIG_DIR/<store>/token.json, 0600), renews
the access token REFRESH_EARLY seconds before it runs out, keeps the owned
list (CACHE_DIR/<store>/owned.json, 0600) and answers sign-out and status
from the files alone. It knows no store's addresses: everything that talks
to a store is the adapter's.

The adapter (one per store, e.g. sources.gog.ADAPTER):
  name            folder under CONFIG_DIR and CACHE_DIR ('gog')
  label           what the user reads ('GOG')
  error           exception class, error(message, kind); kinds: 'auth',
                  'network', 'input', 'save'. Its text never holds a secret.
  REFRESH_EARLY   seconds before expiry the access token is renewed
  PROMPT          the terminal prompt for the pasted code
  BAD_CODE        the message for a paste that isn't a code
  auth_url()      the store's sign-in page
  parse_code(text) -> code | None   (no request)
  exchange(code, get) -> token dict  (access_token, refresh_token,
                  expires_at; optional refresh_expires_at; store's own keys)
  refresh(token, get) -> token dict
  fetch_owned(access, get) -> [{'id': ..., ...}]
  fetch_ids(access, get) -> [id, ...]   (optional: every owned id, DLC too;
                  kept as `owned_ids`; a failure never fails the sync)
  who(token) -> account id (another id drops the old owned list)

Secrets: codes and tokens live in memory and the token file only. The
engine never formats one into a message or a log line."""

import json
import logging
import time
from pathlib import Path

from .. import net, paths, platform

log = logging.getLogger(__name__)


def token_path(store: str) -> Path:
    return paths.CONFIG_DIR / store / 'token.json'


def owned_path(store: str) -> Path:
    return paths.CACHE_DIR / store / 'owned.json'


def read(path: Path):
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def save(adapter, path: Path, obj, message: str, replace: bool = False) -> bool:
    """net.write_private; a full disk or a locked folder is adapter.error
    (kind 'save'), its text without the file's contents. `replace` only
    replaces a file that is still there (a renewed token after Sign out
    is dropped); returns whether it was written."""
    if replace and not path.exists():
        return False
    try:
        net.write_private(path, obj)
    except OSError:
        log.warning("%s: can't write %s", adapter.name, path.name)
        raise adapter.error(message, 'save') from None
    return True


def _time(token: dict, key: str) -> float:
    try:
        return float(token.get(key) or 0)
    except (TypeError, ValueError):
        return 0.0


def _call(adapter, fn, *args):
    """An adapter call that talks to the store. Its own error passes; any
    other exception (a NetError whose text holds the URL and code
    included) becomes error('network') without that text."""
    try:
        return fn(*args)
    except adapter.error:
        raise
    except Exception:
        log.warning("%s: request failed", adapter.name)
        raise adapter.error(f"{adapter.label} request failed", 'network') from None


def _checked(adapter, token, what: str) -> dict:
    if not isinstance(token, dict) or not token.get('access_token') \
            or not token.get('refresh_token'):
        raise adapter.error(f"{what} failed ({adapter.label}'s answer had no token)", 'auth')
    return token


def sign_in(adapter, text: str, get=None) -> dict:
    """Trade the pasted code for tokens and keep them: {signed_in, user_id}.
    A bad paste is refused before any request. Another account (or none
    known before) drops the old owned list, even if the first sync fails."""
    get = get or net.get
    code = adapter.parse_code(text)
    if code is None:
        raise adapter.error(adapter.BAD_CODE, 'input')
    token = _checked(adapter, _call(adapter, adapter.exchange, code, get), f"{adapter.label} sign-in")
    user = adapter.who(token)
    old = read(token_path(adapter.name)) or {}
    if not old or adapter.who(old) != user:
        owned_path(adapter.name).unlink(missing_ok=True)
    save(adapter, token_path(adapter.name), token, f"Couldn't save the {adapter.label} sign-in")
    return {'signed_in': True, 'user_id': user}


def sign_out(adapter) -> None:
    """Forget the tokens and the owned list."""
    for path in (token_path(adapter.name), owned_path(adapter.name)):
        path.unlink(missing_ok=True)


def auth_again(adapter) -> str:
    return f"Sign in to {adapter.label} again"


def access(adapter, get=None) -> str:
    """A usable access token, renewed first when it's within
    adapter.REFRESH_EARLY of expiring. error('auth') when signed out, the
    refresh token has run out, or the store refused."""
    get = get or net.get
    path = token_path(adapter.name)
    fresh = _fresh(adapter, read(path))
    if fresh:
        return fresh
    # Renew under a lock shared by every Nexus process, reading the token
    # again: another one may have renewed it (a refresh token is often
    # single-use) or the user signed out meanwhile.
    with platform.file_lock(str(path) + '.lock'):
        token = read(path)
        fresh = _fresh(adapter, token)
        if fresh:
            return fresh
        if 'refresh_expires_at' in token and _time(token, 'refresh_expires_at') <= time.time():
            raise adapter.error(auth_again(adapter), 'auth')
        token = _checked(adapter, _call(adapter, adapter.refresh, token, get),
                         f"Renewing {adapter.label} sign-in")
        if not save(adapter, path, token, f"Couldn't save the {adapter.label} sign-in",
                    replace=True):
            raise adapter.error(f"Not signed in to {adapter.label}", 'auth')
        return token['access_token']


def _fresh(adapter, token):
    """The access token when it has more than REFRESH_EARLY left; None when
    it needs renewing; error('auth') when signed out."""
    if not token or not token.get('refresh_token'):
        raise adapter.error(f"Not signed in to {adapter.label}", 'auth')
    left = _time(token, 'expires_at') - time.time()
    if token.get('access_token') and left > adapter.REFRESH_EARLY:
        return token['access_token']
    return None


def owned_cache(adapter) -> dict:
    c = read(owned_path(adapter.name)) or {}
    games = c.get('games')
    ids, dlc = c.get('owned_ids'), c.get('dlc')
    return {'synced_at': c.get('synced_at'), 'games': games if isinstance(games, list) else [],
            'error': c.get('error') if isinstance(c.get('error'), dict) else None,
            **({'owned_ids': ids} if isinstance(ids, list) else {}),
            **({'dlc': dlc} if isinstance(dlc, list) else {})}


def _ids(adapter, token, get):
    """The adapter's every-owned-id list as strings, or None (no such call,
    or it failed: the games sync goes on without it)."""
    if not hasattr(adapter, 'fetch_ids'):
        return None
    try:
        return [str(i) for i in adapter.fetch_ids(token, get)]
    except Exception:                             # noqa: BLE001 - extra, never a failure
        log.warning("%s: the owned id list wasn't read", adapter.name)
        return None


def sync(adapter, get=None) -> dict:
    """Read the account's games into the owned cache (deduped by id) and
    return it. A failure keeps the games already cached and records the
    error ({kind, message, at}). error('auth') when not signed in."""
    get = get or net.get
    old = owned_cache(adapter)
    if not token_path(adapter.name).exists():
        raise adapter.error(f"Not signed in to {adapter.label}", 'auth')
    try:
        token = access(adapter, get)
        games = _call(adapter, adapter.fetch_owned, token, get)
    except adapter.error as e:
        log.warning("%s: sync failed (%s)", adapter.name, e.kind)
        out = {**old, 'error': {'kind': e.kind,
                                'message': auth_again(adapter) if e.kind == 'auth' else str(e),
                                'at': time.time()}}
    else:
        extra = dict(getattr(games, 'extra', None) or {})   # e.g. Epic's owned DLC
        seen = set()
        games = [g for g in games if not (g['id'] in seen or seen.add(g['id']))]
        out = {'synced_at': time.time(), 'games': games, 'error': None, **extra}
        ids = _ids(adapter, token, get)
        if ids is not None:
            out['owned_ids'] = ids
        elif 'owned_ids' in old:                  # keep the last good list
            out['owned_ids'] = old['owned_ids']
    if token_path(adapter.name).exists():         # not signed out meanwhile
        save(adapter, owned_path(adapter.name), out, f"Couldn't save the {adapter.label} game list")
    return out


def status(adapter) -> dict:
    """{signed_in, synced_at, count, error}: the files only, no request."""
    c = owned_cache(adapter)
    return {'signed_in': bool((read(token_path(adapter.name)) or {}).get('refresh_token')),
            'synced_at': c['synced_at'], 'count': len(c['games']), 'error': c['error']}
