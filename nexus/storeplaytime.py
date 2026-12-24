"""Play time back to the stores (w-261): after a session of a game Nexus
installed from Epic or GOG, the store hears about it, the way Heroic does
it, when that store's switch is on ([epic] / [gog] send_playtime, off by
default). Sessions wait in a private queue (DATA_DIR/store-playtime/queue.json)
and `flush` sends them; offline, a 401, 429 or 5xx keeps a session for next
time, any other refusal drops it, and nothing older than KEEP_DAYS is sent.
The queue is only changed under its lock, never held while sending: a game
that closes meanwhile adds its session safely.

- Epic: PUT library-service .../playtime/account/<account id>, the game's
  app name as artifactId, ISO start and end, a machine id kept here.
- GOG: POST gameplay.gog.com/games/<product id>/users/<user id>/sessions,
  the start as unix seconds and the whole minutes played.

Only games installed from that store (registry `store` + `store_id`) are
ever sent; a run under a minute is not."""

import contextlib
import json
import logging
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import net, paths, platform

log = logging.getLogger(__name__)

EPIC_URL = ('https://library-service.live.use1a.on.epicgames.com'
            '/library/api/public/playtime/account/{who}')
GOG_URL = 'https://gameplay.gog.com/games/{game}/users/{who}/sessions'
STORES = ('epic', 'gog')
KEEP_DAYS = 30
RETRY = (401, 429)                 # and None (no answer), 5xx


class NotSignedIn(Exception):
    pass


def queue_path() -> Path:
    return paths.DATA_DIR / 'store-playtime' / 'queue.json'     # its own 0700 folder


def _load() -> dict:
    try:
        data = json.loads(queue_path().read_text(encoding='utf-8'))
    except (OSError, ValueError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    if not isinstance(data.get('sessions'), list):
        data['sessions'] = []
    return data


def _save(data: dict) -> None:
    try:
        net.write_private(queue_path(), data)
    except OSError as e:
        log.warning("store play time: couldn't save the queue: %s", e)


def _lock(name: str = 'queue.json'):
    folder = queue_path().parent
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    return platform.file_lock(folder / (name + '.lock'))


def _forget(s: dict) -> None:
    """Take one session, sent or dropped, out of the queue as it is now."""
    with _lock():
        data = _load()
        with contextlib.suppress(ValueError):
            data['sessions'].remove(s)
        _save(data)


def _enabled(store: str) -> bool:
    from .cli.config import load_config
    return bool(load_config().get(f'send_playtime_{store}'))


def _adapter(store: str):
    from .sources import epic, gog
    return {'epic': epic.ADAPTER, 'gog': gog.ADAPTER}[store]


def _access(store: str) -> str:
    """A fresh access token for the store; NotSignedIn when there is none."""
    from .sources import account
    try:
        return account.access(_adapter(store))
    except Exception as e:                  # noqa: BLE001 — the store's own error class
        raise NotSignedIn(store) from e


def _who(store: str) -> str:
    from .sources import account
    a = _adapter(store)
    return a.who(account.read(account.token_path(a.name)) or {})


def _utc(t: datetime) -> datetime:
    return t.astimezone(timezone.utc)       # a naive time is the local clock's


def record(entry: dict, start: datetime, end: datetime) -> bool:
    """Queue one session of `entry` (from the launch tracker); True when
    queued. Nothing for another kind of game, a run under a minute, or a
    store whose switch is off."""
    store, game = entry.get('store'), str(entry.get('store_id') or '')
    if store not in STORES or not game or (end - start).total_seconds() < 60:
        return False
    if not _enabled(store):
        return False
    try:
        with _lock():
            data = _load()
            data['sessions'].append({
                'store': store, 'game': game, 'slug': entry.get('slug'),
                'start': _utc(start).isoformat(), 'end': _utc(end).isoformat()})
            _save(data)
    except OSError as e:
        log.warning("store play time: couldn't queue a session: %s", e)
        return False
    return True


def _machine() -> str:
    with _lock():
        data = _load()
        if not data.get('machine'):
            data['machine'] = str(uuid.uuid4())
            _save(data)
        return data['machine']


def _request(s: dict) -> tuple[str, str, dict]:
    start, end = (datetime.fromisoformat(s[k]) for k in ('start', 'end'))
    if s['store'] == 'epic':
        z = lambda t: t.strftime('%Y-%m-%dT%H:%M:%S.000Z')     # noqa: E731
        return 'PUT', EPIC_URL.format(who=_who('epic')), {
            'machineId': _machine(), 'artifactId': s['game'],
            'startTime': z(start), 'endTime': z(end), 'startSegment': True, 'endSegment': True}
    return 'POST', GOG_URL.format(game=s['game'], who=_who('gog')), {
        'session_date': int(start.timestamp()),
        'time': int((end - start).total_seconds() // 60)}


def _net_post(url, data, headers, method):
    return net.post(url, data, headers, timeout=15, secret=True, method=method)


def flush(post=None, now: datetime | None = None) -> dict:
    """Send what waits; {'sent': n, 'kept': n, 'dropped': n}. `post`:
    (url, data, headers, method) -> bytes, for a test's stand-in."""
    post = post or _net_post
    now = _utc(now or datetime.now(timezone.utc))
    try:
        with _lock('flush'):                # one sender at a time: nothing goes twice
            return _flush(post, now)
    except OSError as e:
        log.warning("store play time: couldn't open the queue: %s", e)
        return {'sent': 0, 'kept': len(_load()['sessions']), 'dropped': 0}


def _flush(post, now: datetime) -> dict:
    kept, sent, dropped = 0, 0, 0
    tokens: dict[str, str | None] = {}
    for s in _load()['sessions']:
        try:
            end = datetime.fromisoformat(s['end'])
            if s.get('store') not in STORES or now - end > timedelta(days=KEEP_DAYS) \
                    or not _enabled(s['store']):
                dropped += 1
                _forget(s)
                continue
        except (KeyError, TypeError, ValueError):
            dropped += 1
            _forget(s)
            continue
        store = s['store']
        if store not in tokens:
            try:
                tokens[store] = _access(store)
            except NotSignedIn:
                tokens[store] = None
        if not tokens[store]:
            kept += 1                       # signed out for now: maybe later
            continue
        try:
            method, url, body = _request(s)
            post(url, json.dumps(body).encode(), {
                'Authorization': f'Bearer {tokens[store]}',
                'Content-Type': 'application/json'}, method)
            sent += 1
            _forget(s)
        except net.NetError as e:
            status = getattr(e, 'status', None)
            if status is None or status in RETRY or status >= 500:
                kept += 1
            else:
                dropped += 1
                _forget(s)
                log.info("store play time: %s refused a session (HTTP %s)", store, status)
    return {'sent': sent, 'kept': kept, 'dropped': dropped}
