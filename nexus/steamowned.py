"""Owned Steam games from the user's own Web API key (w-246), so games you
own but haven't installed show in the Library without Game-db.

Steam keeps no readable ownership list on disk; IPlayerService/GetOwnedGames
with the [steam] web_api_key (the same key Steam friends use) answers it.
`refresh()` asks at most once a day (the agent, or the window's alerts
check when no agent runs) into CACHE_DIR/steam-owned.json (0600: it is
personal); `owned_library()` and `status()` only read that file.

A profile whose "Game details" are not public answers with nothing:
`status` 'empty', which the Steam account card explains. Game-db's library
stays a source when it is set up: `owned_library()` gives one row per appid,
Game-db's first, with the larger play time.

stdlib only, and the same on Windows."""

import json
import time
from datetime import datetime, timezone

from nexus import net
from nexus import paths as NX

TTL = 24 * 3600
V = 1


def path():
    return NX.CACHE_DIR / 'steam-owned.json'


def _read() -> dict:
    try:
        data = json.loads(path().read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) and data.get('v') == V else {}


def _account() -> 'tuple[str | None, str | None]':
    """(key, steamid) the way Steam friends pick them; None for what is missing."""
    from nexus.cli import friends as F
    try:
        key = F.settings().get('key')
        me = F.whose().get('steamid') if key else None
    except Exception:                       # noqa: BLE001 — a config or Steam folder Nexus can't read
        return None, None
    return key or None, me or None


def _iso(ts) -> 'str | None':
    try:
        ts = int(ts)
    except (TypeError, ValueError):
        return None
    if ts <= 0:
        return None
    return datetime.fromtimestamp(ts, timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def _games(resp: dict) -> list[dict]:
    out = []
    for g in resp.get('games') or []:
        try:
            appid = int(g['appid'])
            minutes = int(g.get('playtime_forever') or 0)
        except (KeyError, TypeError, ValueError):
            continue
        out.append({'appid': appid, 'title': str(g.get('name') or appid),
                    'playtimeMinutes': minutes, 'lastPlayedAt': _iso(g.get('rtime_last_played'))})
    return out


def fetch(key: str, steamid: str) -> 'tuple[str, list[dict]]':
    """('games' | 'empty', rows). FriendsError when Steam can't be asked."""
    from nexus.cli import friends as F
    _st, data = F._get('IPlayerService/GetOwnedGames/v1',
                       {'steamid': steamid, 'include_appinfo': 1,
                        'include_played_free_games': 1}, key)
    resp = data.get('response') if isinstance(data, dict) else None
    if not isinstance(resp, dict):
        raise F.FriendsError('offline', "Steam sent an answer Nexus couldn't read.", 200)
    if 'game_count' not in resp and not resp.get('games'):
        return 'empty', []
    return 'games', _games(resp)


def _status(c: dict) -> dict:
    return {'status': c.get('status'), 'count': len(c.get('games') or []),
            'synced_at': c.get('synced_at'), 'error': c.get('error')}


def status() -> dict:
    """{status: 'games' | 'empty' | None, count, synced_at, error}: the file only."""
    return _status(_read())


def refresh(force: bool = False, now: 'float | None' = None) -> dict:
    """Ask Steam when the cache is older than TTL (or `force`), a key is
    set and the Steam account is known; return status(). A failure keeps
    the last good list, records the error (never the key) and waits a TTL
    too, so a refused key costs one request a day."""
    from nexus.cli import friends as F
    now = time.time() if now is None else now
    key, me = _account()
    if not key or not me:
        return {'status': None, 'count': 0, 'synced_at': None, 'error': None}
    c = _read()
    if c.get('steamid') != me:
        c = {}
    if c and not force and now - (c.get('asked_at') or 0) < TTL:
        return _status(c)
    out = {'v': V, 'steamid': me, 'asked_at': now, 'status': c.get('status'),
           'games': c.get('games') or [], 'synced_at': c.get('synced_at'), 'error': None}
    try:
        out['status'], out['games'] = fetch(key, me)
        out['synced_at'] = now
    except F.FriendsError as e:
        out['error'] = {'kind': e.kind, 'message': F.mask(e.args[0], key)}
    try:
        net.write_atomic(path(), json.dumps(out, separators=(',', ':')), mode=0o600)
    except OSError:
        pass                                # asked again next time
    return _status(out)


def own_games() -> list[dict]:
    """The key's list, cache only; [] without a key or for another account."""
    c = _read()
    if not c.get('games'):
        return []
    key, me = _account()
    if not key or c.get('steamid') != me:
        return []
    return [g for g in c['games'] if isinstance(g, dict) and isinstance(g.get('appid'), int)]


def owned_library() -> list[dict]:
    """Cache-only (never network): every owned Steam game Nexus knows of,
    one row per appid, in gamedb.owned_library()'s shape — Game-db's rows
    first (with the larger play time of the two), then the key's."""
    from nexus import gamedb
    try:
        rows = [dict(g) for g in gamedb.owned_library()]
    except Exception:                       # noqa: BLE001 — optional
        rows = []
    mine = {g['appid']: g for g in own_games()}
    seen = set()
    for g in rows:
        seen.add(g['appid'])
        k = mine.get(g['appid'])
        if k and k['playtimeMinutes'] > int(g.get('playtimeMinutes') or 0):
            g['playtimeMinutes'] = k['playtimeMinutes']
    return rows + [g for a, g in mine.items() if a not in seen]
