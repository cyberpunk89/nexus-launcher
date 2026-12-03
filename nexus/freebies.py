"""Free games to claim right now, from GamerPower's public giveaways list
(no key, no account, no personal data): Epic, Steam, GOG, itch.io and
DRM-free giveaways. Nexus never claims anything; it shows the list, filtered
by the stores the user picked (My services), and alerts on a new one.

    load()          {items, fetched_at, stale, error}: the cached list, fetched
                    when older than 2 h; an outage serves the last good copy
                    flagged stale
    services()      the ticked stores (library.json deals_state.services)
    filter_services / ends_label / current

Only the CLI fetches (nexus-cli --freebies --json); the GUI runs that and
never touches the network itself. Attribution (a link to GamerPower.com) is
required by GamerPower and shown under the Free list."""

import json
import re
import time
from datetime import datetime, timezone
from pathlib import Path

from . import net
from .paths import CACHE_DIR

URL = 'https://www.gamerpower.com/api/giveaways?type=game&platform=pc'
SITE = 'https://www.gamerpower.com'
CACHE = CACHE_DIR / 'freebies.json'
MAX_AGE = 2 * 3600                   # a cached list is fresh this long
FAIL_TTL = 600                       # a failed fetch isn't retried for 10 minutes
RATE_TTL = 3600                      # ... and for an hour after a 429

# (key, chip label, short label for a badge, GamerPower platform name)
STORES = (('epic', 'Epic', 'Epic', 'epic games store'),
          ('steam', 'Steam', 'Steam', 'steam'),
          ('gog', 'GOG', 'GOG', 'gog'),
          ('itch', 'itch.io', 'itch.io', 'itch.io'),
          ('drmfree', 'DRM-free', 'DRM-free', 'drm-free'))
SERVICES = tuple(s[0] for s in STORES)
LABEL = {s[0]: s[2] for s in STORES}
CHIP = {s[0]: s[1] for s in STORES}
_BY_NAME = {s[3]: s[0] for s in STORES}


def _fetch() -> list:
    """The raw giveaways (one GET; platform=pc, filtered locally because
    GamerPower rejects combined platforms)."""
    data = json.loads(net.get(URL, timeout=20).decode('utf-8'))
    if not isinstance(data, list):
        raise ValueError("unexpected giveaways reply")
    return data


def _end(value) -> float | None:
    """end_date ("YYYY-MM-DD HH:MM:SS", no zone: read as UTC) as epoch
    seconds; None for "N/A" or anything unreadable."""
    try:
        d = datetime.strptime(str(value).strip(), '%Y-%m-%d %H:%M:%S')
    except ValueError:
        return None
    return d.replace(tzinfo=timezone.utc).timestamp()


_STORE_WORD = (r"(?:epic|steam|gog|itch|indiegala|drm|ubisoft|origin|ea\b|amazon|prime|humble|"
               r"fanatical|stove|microsoft|xbox|battle\.net)")
_SUFFIX = re.compile(r"\s+(?:key\s+)?giveaway\s*$", re.I)
_STORE_GROUP = re.compile(rf"\s*\(\s*{_STORE_WORD}[^()]*\)\s*$", re.I)


def clean_title(title: str) -> str:
    """GamerPower's trailing "Giveaway" / "Key Giveaway" and a store group in
    brackets go: "Bread and Fred (Epic Games) Giveaway" -> "Bread and Fred"."""
    out = _STORE_GROUP.sub('', _SUFFIX.sub('', title.strip())).strip()
    return out or title.strip()


def _claim_url(r: dict) -> str | None:
    """The giveaway's redirect to the store, or (when that is missing, or the
    "n-a" placeholder) its GamerPower page; None when both are placeholders.
    https only."""
    for key in ('open_giveaway_url', 'gamerpower_url'):
        u = r.get(key)
        if isinstance(u, str) and u.startswith('https://') \
                and not u.rstrip('/').lower().endswith('/n-a'):
            return u
    return None


def parse(rows) -> list[dict]:
    """Games with a known store and an https claim link, in GamerPower's
    order. `ends_at` is epoch seconds or None (no end given). Expired ones
    are kept (current() drops them when served)."""
    out = []
    for r in rows if isinstance(rows, list) else ():
        if not isinstance(r, dict) or str(r.get('type') or '').lower() != 'game':
            continue
        names = [p.strip().lower() for p in str(r.get('platforms') or '').split(',')]
        stores = [k for k, *_ in STORES if any(_BY_NAME[n] == k for n in names if n in _BY_NAME)]
        url = _claim_url(r)
        if not stores or not url or not isinstance(r.get('id'), int) or not r.get('title'):
            continue
        worth = str(r.get('worth') or '').strip()
        img = [u for u in (r.get('image'), r.get('thumbnail'))
               if isinstance(u, str) and u.startswith('https://')]
        out.append({'id': r['id'], 'title': clean_title(str(r['title'])), 'store': stores[0],
                    'stores': stores, 'store_label': LABEL[stores[0]],
                    'worth': None if worth.upper() in ('', 'N/A') else worth,
                    'image': img[0] if img else None, 'url': url,
                    'ends_at': _end(r.get('end_date'))})
    return out


def current(items: list[dict], now: float | None = None) -> list[dict]:
    now = time.time() if now is None else now
    return [g for g in items if g.get('ends_at') is None or g['ends_at'] > now]


def filter_services(items: list[dict], services) -> list[dict]:
    ticked = set(services or ())
    return [g for g in items if ticked & set(g.get('stores') or [g.get('store')])]


def by_store(items: list[dict], services) -> list[tuple[str, list[dict]]]:
    """[(store, items)] for the Free section's groups (w-200): each game once,
    under its first ticked store, stores in SERVICES order, empty ones left
    out. A GOG + DRM-free game sits under GOG, or under DRM-free when only
    that is ticked."""
    ticked = [s for s in SERVICES if s in set(services or ())]
    groups: dict[str, list[dict]] = {s: [] for s in ticked}
    for g in items:
        mine = g.get('stores') or [g.get('store')]
        home = next((s for s in ticked if s in mine), None)
        if home:
            groups[home].append(g)
    return [(s, groups[s]) for s in ticked if groups[s]]


def ends_label(item: dict, now: float | None = None) -> str:
    """"ends in 2d" / "ends in 5h" / "ends today"; empty without an end (or
    once it's past). Coarse on purpose: the end time has no zone."""
    end = item.get('ends_at')
    now = time.time() if now is None else now
    if end is None or end <= now:
        return ""
    left = end - now
    if left >= 86400:
        return f"ends in {int(left // 86400)}d"
    if left >= 3600:
        return f"ends in {int(left // 3600)}h"
    return "ends today"


def services(path: Path | None = None) -> list[str]:
    """The ticked stores, in the usual order: library.json's
    deals_state.services (a plain read; the GUI writes it). Never saved or
    unreadable: all of them."""
    from .paths import CONFIG_DIR
    try:
        blob = json.loads((path or CONFIG_DIR / 'library.json').read_text(encoding='utf-8'))
        saved = blob['deals_state']['services']
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return list(SERVICES)
    if not isinstance(saved, list):
        return list(SERVICES)
    ticked = [s for s in SERVICES if s in saved]
    return ticked if ticked or not saved else list(SERVICES)   # [] is "none"; junk is not


def clear_cache() -> None:
    CACHE.unlink(missing_ok=True)


def _read() -> dict:
    try:
        blob = json.loads(CACHE.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}
    return blob if isinstance(blob, dict) else {}


def load(refresh: bool = False, cache_only: bool = False, now: float | None = None) -> dict:
    """{items, fetched_at, stale, error}. Fresh cache (< 2 h) is reused
    unless `refresh`; a failure serves the last good copy with stale=True and
    error={message}, and isn't retried for 10 minutes (an hour after a 429).
    With no copy at all: no items and the error. `cache_only` never fetches."""
    now = time.time() if now is None else now
    blob = _read()
    rows = blob.get('items') if isinstance(blob.get('items'), list) else None
    fetched = blob.get('fetched_at') if isinstance(blob.get('fetched_at'), (int, float)) else None
    err = blob.get('error') if isinstance(blob.get('error'), dict) else None

    def out(stale: bool, error) -> dict:
        return {'items': current(rows or [], now), 'fetched_at': fetched, 'stale': stale,
                'error': error}

    fresh = rows is not None and fetched is not None and now - fetched < MAX_AGE
    if cache_only or (fresh and not refresh):
        return out(not fresh, err if not fresh else None)
    if err and (err.get('retry_at') or 0) > now and (not refresh or err.get('rate')):
        return out(True, {'message': err.get('message', 'unavailable'), 'at': err.get('at')})
    try:
        rows = parse(_fetch())
    except (net.NetError, ValueError, KeyError, TypeError, UnicodeDecodeError) as e:
        rate = getattr(e, 'status', None) == 429
        wait = min(max(e.retry_after or RATE_TTL, 60), 86400) if rate else FAIL_TTL
        err = {'message': str(e) or type(e).__name__, 'at': now, 'retry_at': now + wait,
               'rate': rate}
        net.save_json(CACHE, {'items': rows, 'fetched_at': fetched, 'error': err})
        return out(True, {'message': err['message'], 'at': now})
    fetched = now
    net.save_json(CACHE, {'items': rows, 'fetched_at': fetched, 'error': None})
    return out(False, None)
