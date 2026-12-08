"""Which installed store games have a newer build in the store (w-208).
Shaped like repackfeed.updates: `check(entries)` asks the store, `updates(
entries)` reads what it found without going anywhere (the Library calls it).

The question is the store's build list for each game, nothing signed, at
most every 12 hours per game. When the store can't be reached or the
account is signed out the check stops at that first error, writes nothing,
prints nothing and never raises: an offline machine just keeps what it knew."""

import importlib
import json
import logging
import time

from . import net, paths
from .sources import CONTENT_ADAPTERS

log = logging.getLogger(__name__)

TTL = 12 * 3600                 # seconds a game's answer stays fresh
_STOP = ('network', 'auth')     # errors that say the same of every game


def cache_path():
    return paths.CACHE_DIR / 'store-builds.json'


def _key(entry: dict) -> str | None:
    store, pid = entry.get('store'), entry.get('store_id')
    if entry.get('adopted'):            # another launcher keeps that copy up to date
        return None
    return f"{store}:{pid}" if store in CONTENT_ADAPTERS and pid else None


def _load() -> dict:
    """{'store:id': {build, version, checked_at}}; {} when there is none."""
    try:
        data = json.loads(cache_path().read_text(encoding='utf-8'))
        games = data.get('games')
        return games if data.get('v') == 1 and isinstance(games, dict) else {}
    except (OSError, ValueError, AttributeError):
        return {}


def _ask(entry: dict) -> 'dict | None':
    """The store's newest build for this game: {build, version} or None."""
    adapter = importlib.import_module(CONTENT_ADAPTERS[entry['store']])
    return adapter.latest(entry['store_id'], entry.get('store_platform') or 'windows')


def check(entries, *, latest=None, now: float | None = None) -> dict:
    """Ask the store about the installed store games in `entries` (registry
    entries) whose answer is older than 12 hours, then keep the answers.
    `latest(entry) -> {build, version} | None` is the seam for tests. Returns
    what is known (the same as _load() after it)."""
    latest = latest or _ask
    now = time.time() if now is None else now
    known = _load()
    fresh = dict(known)
    asked, stopped = set(), set()      # stopped: stores that were offline or signed out
    try:
        for e in entries:
            key = _key(e)
            if key is None or key in asked or e['store'] in stopped:
                continue
            asked.add(key)
            if now - float(fresh.get(key, {}).get('checked_at') or 0) < TTL:
                continue
            try:
                got = latest(e)
            except Exception as err:
                kind = getattr(err, 'kind', None)
                if kind in _STOP or isinstance(err, (net.NetError, OSError)):
                    stopped.add(e['store'])     # offline or signed out: that store is skipped
                    continue
                log.debug("store update check for %s: %s", key, type(err).__name__)
                got = None                       # this game only: asked again in 12 hours
            old = fresh.get(key, {})
            fresh[key] = {'build': (got or old).get('build'),
                          'version': (got or old).get('version'), 'checked_at': now}
    except Exception:
        return known
    if fresh != known:
        try:
            net.write_atomic(cache_path(), json.dumps({'v': 1, 'games': fresh}))
        except OSError:
            pass
    return fresh


def updates(entries) -> dict:
    """{slug: {build, version}} for the installed store games the store has a
    newer build of (as `check` last found), or that are part-way through an
    update. Offline: reads the cache only."""
    known = _load()
    out = {}
    for e in entries:
        key = _key(e)
        if key is None or not e.get('slug'):
            continue
        seen = known.get(key) or {}
        build = seen.get('build')
        if build and str(build) != str(e.get('store_build')):
            out[e['slug']] = {'build': str(build), 'version': seen.get('version') or ''}
        elif e.get('store_updating'):
            out[e['slug']] = {'build': str(e['store_updating']), 'version': ''}
    return out
