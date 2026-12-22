"""Deals without Game-db (w-256): the user's Steam wishlist, priced from
Steam's public store, in the shape Game-db's summary has, so the Deals page
reads one shape whichever side it came from.

Needs only a Steam account on this PC (friends.whose(): the same account the
friends and owned-games code use); no Web API key and no Game-db.
  wishlist  IWishlistService/GetWishlist  (no key; a private list answers {})
  prices    store appdetails?filters=price_overview, 50 games a request
  details   store appdetails, one game a request: title, release date. Kept
            7 days for a released game, 1 day for an unreleased one.
An optional IsThereAnyDeal key ([itad] key, ITAD_API_KEY) adds each game's
lowest price ever (atHistoricalLow, historicalLowStr); without one that part
is simply absent. ITAD allows 1,000 requests per 5 minutes: lows are kept a
day, ids for good, and asked in batches of 200. The key goes in a header,
never a URL, argv or an error message.

`refresh()` is the network side (the CLI's --gamedb job) and `summary()` the
read: both answer {data, fetched_at, stale, error, source}. Everything lives
in CACHE_DIR/steam-deals.json (0600: a wishlist is personal). A failure keeps
the last good copy and waits RETRY before asking again.

stdlib only, and the same on Windows."""

import json
import locale
import os
import re
import time
from datetime import datetime, timezone

from nexus import facts, net, storeinfo
from nexus import paths as NX

V = 1
TTL = 3600                       # the wishlist and its prices: an hour
RETRY = 900                      # after a failure, or while details are still coming in
DETAIL_TTL = 7 * 86400           # a released game's name and date
SOON_TTL = 86400                 # an unreleased game's date moves
LOW_TTL = 86400                  # ITAD: a game's lowest price, a day
ID_TTL = 7 * 86400               # ITAD: a game with no id yet is asked about again after this
BATCH = 50                       # appids per price request
DETAIL_BUDGET = 45               # seconds of one-game requests per refresh (the page waits 90)
SAVE_EVERY = 25                  # ... and the cache is written this often, so none of it is lost
LIMIT = 8 << 20
STEAM_SHOP = 61                  # ITAD's id for Steam
ITAD = 'https://api.isthereanydeal.com'
ITAD_SITE = 'https://isthereanydeal.com'
ITAD_KEY_URL = 'https://isthereanydeal.com/apps/'
WISHLIST = 'https://api.steampowered.com/IWishlistService/GetWishlist/v1/?steamid={sid}'
PRICES = ('https://store.steampowered.com/api/appdetails?appids={ids}'
          '&filters=price_overview&cc={cc}')
DETAILS = 'https://store.steampowered.com/api/appdetails?appids={id}&l=english&cc={cc}'
PRIVATE = ("Steam sent no wishlist. If you have games on it, Steam keeps it private: make "
           "Game details public on Steam (Edit Profile \u203a Privacy Settings).")


def path():
    return NX.CACHE_DIR / 'steam-deals.json'


# ---- who, where, which key -------------------------------------------------

def steamid() -> 'str | None':
    """The Steam account on this PC, as the friends code picks it."""
    from nexus.cli import friends as F
    try:
        return F.whose().get('steamid') or None
    except Exception:                       # noqa: BLE001 — a config or Steam folder Nexus can't read
        return None


def available() -> bool:
    """A Steam account is known, so Deals can come from its wishlist."""
    return steamid() is not None


def country() -> str:
    """Two letters for Steam's prices: [deals] country, else the system's own
    region, else US."""
    from nexus.cli.config import load_config
    try:
        cc = str(load_config().get('deals_country') or '').strip()
    except Exception:                       # noqa: BLE001
        cc = ''
    if not re.fullmatch(r'[A-Za-z]{2}', cc):
        try:
            loc = locale.getlocale()[0] or ''
        except (ValueError, TypeError):
            loc = ''
        m = re.search(r'_([A-Za-z]{2})\b', loc)
        cc = m[1] if m else 'US'
    return cc.upper()


def itad_key() -> 'str | None':
    from nexus.cli.config import load_config
    try:
        return load_config().get('itad_key') or None
    except Exception:                       # noqa: BLE001
        return None


def mask(text, key: 'str | None') -> str:
    text = str(text)
    if key and len(key) >= 6:
        text = text.replace(key, '***')
    return re.sub(r'(?i)(key=)[^&\s"\']+', r'\1***', text)


# ---- the network (the one seam tests replace) -------------------------------

def _json(url: str, body: 'list | None' = None, key: 'str | None' = None):
    """Parsed JSON from `url` (a POST with `body`). The key rides in a header.
    Raises net.NetError or ValueError, never with the key in the message."""
    try:
        if body is None:
            raw = net.get(url, timeout=20, limit=LIMIT)
        else:
            raw = net.post(url, json.dumps(body).encode(),
                           {'Content-Type': 'application/json',
                            **({'ITAD-API-Key': key} if key else {})},
                           timeout=20, secret=True, limit=LIMIT)
    except net.NetError as e:
        raise net.NetError(mask(e, key), getattr(e, 'status', None)) from None
    return json.loads(raw.decode('utf-8', 'replace'))


# ---- parsing Steam ------------------------------------------------------------

def _iso(ts) -> 'str | None':
    try:
        ts = int(ts)
    except (TypeError, ValueError):
        return None
    if ts <= 0:
        return None
    return datetime.fromtimestamp(ts, timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def wishlist_rows(resp) -> 'list[dict] | None':
    """[{appid, added}] from the GetWishlist answer, in Steam's priority
    order; None when Steam sent no list (private or empty). Anything but a
    dict with an object `response` is a bad answer: ValueError."""
    r = resp.get('response') if isinstance(resp, dict) else None
    if not isinstance(r, dict):
        raise ValueError("Steam sent an answer Nexus couldn't read")
    items = r.get('items')
    if not items:
        return None
    if not isinstance(items, list):
        raise ValueError("Steam sent an answer Nexus couldn't read")
    rows = []
    for it in items:
        try:
            rows.append({'appid': int(it['appid']), 'added': _iso(it.get('date_added'))})
        except (KeyError, TypeError, ValueError):
            continue
    return rows or None


def release_fields(rel) -> dict:
    """releaseDate (ISO, a month as its 1st, none for a year or 'Coming soon')
    and releaseDateText, from Steam's release_date {coming_soon, date}."""
    text = str((rel or {}).get('date') or '').strip()
    _y, day = facts.parse_release(text)
    iso = None
    if day and len(day) == 10:
        iso = day + 'T00:00:00Z'
    elif day and len(day) == 7:
        iso = day + '-01T00:00:00Z'
    return {'releaseDate': iso, 'releaseDateText': text or None}


def _detail(app: dict, now: float) -> 'dict | None':
    if not isinstance(app, dict) or not app.get('name'):
        return None
    rel = app.get('release_date') or {}
    return {'title': str(app['name']), 'coming': bool(rel.get('coming_soon')),
            'free': bool(app.get('is_free')),
            'release': release_fields(rel), 'at': now}


def _money(cents) -> 'float | None':
    try:
        return int(cents) / 100
    except (TypeError, ValueError):
        return None


def price_of(po, coming: bool) -> 'dict | None':
    """Game-db's price object from Steam's price_overview; None for no price."""
    if not isinstance(po, dict):
        return None
    cur, reg = _money(po.get('final')), _money(po.get('initial'))
    if cur is None:
        return None
    try:
        cut = int(po.get('discount_percent') or 0)
    except (TypeError, ValueError):
        cut = 0
    return {'current': cur, 'currentStr': po.get('final_formatted') or f"{cur:.2f}",
            'regular': reg if reg is not None else cur,
            'regularStr': po.get('initial_formatted') or None,
            'onSale': cut > 0, 'cutPct': cut, 'atHistoricalLow': False,
            'historicalLowStr': None, 'currency': po.get('currency'), 'preorder': bool(coming)}


def _like(formatted: str, amount: float) -> str:
    """`amount` written the way `formatted` writes a price ('€41,99' -> '€12,50')."""
    m = re.search(r'\d[\d.,\u00a0 ]*\d|\d', formatted or '')
    if not m:
        return formatted or f"{amount:.2f}"
    tok = m[0]
    frac = re.search(r'[.,](\d{1,2})$', tok)
    dec = frac[0][0] if frac else None
    places = len(frac[1]) if frac else 0
    body = f"{amount:,.{places}f}"                       # 1,234.50
    if dec == ',':
        body = body.replace(',', '\x00').replace('.', ',').replace('\x00', '.')
    elif dec is None and re.search(r'\d[.\u00a0 ]\d{3}', tok):
        body = body.replace(',', re.search(r'\d([.\u00a0 ])\d{3}', tok)[1])
    return formatted[:m.start()] + body + formatted[m.end():]


# ---- IsThereAnyDeal ------------------------------------------------------------

def _itad_lows(appids: list, cc: str, cache: dict, key: str, now: float) -> None:
    """Fill cache['lows'][appid] = {amount, currency, at} for `appids` from
    ITAD, in place. Asks only what is stale; raises net.NetError/ValueError."""
    ids = cache.setdefault('itad_ids', {})
    lows = cache.setdefault('lows', {})
    want = [a for a in appids if now - (lows.get(str(a)) or {}).get('at', 0) >= LOW_TTL]
    need = [a for a in want if not (ids.get(str(a)) or {}).get('gid')
            and now - (ids.get(str(a)) or {}).get('at', 0) >= ID_TTL]
    for i in range(0, len(need), 200):
        part = need[i:i + 200]
        got = _json(f"{ITAD}/lookup/id/shop/{STEAM_SHOP}/v1", [f"app/{a}" for a in part], key)
        for a in part:
            ids[str(a)] = {'gid': (got or {}).get(f"app/{a}"), 'at': now}
    have = [a for a in want if (ids.get(str(a)) or {}).get('gid')]
    for i in range(0, len(have), 200):
        part = have[i:i + 200]
        got = _json(f"{ITAD}/games/historylow/v1?country={cc}",
                    [ids[str(a)]['gid'] for a in part], key)
        by_gid = {r.get('id'): r for r in got or [] if isinstance(r, dict)}
        for a in part:
            low = (by_gid.get(ids[str(a)]['gid']) or {}).get('low')
            amt = ((low or {}).get('price') or {}).get('amount')
            if isinstance(amt, (int, float)):
                lows[str(a)] = {'amount': float(amt),
                                'currency': ((low or {}).get('price') or {}).get('currency'),
                                'at': now}
            else:
                lows[str(a)] = {'amount': None, 'currency': None, 'at': now}


def with_low(price: 'dict | None', low: 'dict | None') -> 'dict | None':
    """`price` with the lowest price ever from `low` (when in the same currency)."""
    if not price or not low or low.get('amount') is None or price.get('currentStr') == 'Free' \
            and not price.get('currency'):
        return price
    if low.get('currency') and price.get('currency') and low['currency'] != price['currency']:
        return price
    amount = min(low['amount'], price['current'])       # a sale below ITAD's record is the record
    return {**price, 'historicalLowStr': _like(price['currentStr'], amount),
            'atHistoricalLow': price['current'] <= low['amount'] + 0.005}


# ---- building the summary -------------------------------------------------------

def build(rows: list, cache: dict, prices: dict, cc: str) -> dict:
    """Game-db's summary shape from the wishlist `rows`, the cached details
    and the {appid: price_overview} answer."""
    lows = cache.get('lows') or {}
    apps = cache.get('apps') or {}
    wishlist, currency = [], None
    for r in rows:
        d = apps.get(str(r['appid']))
        if not d or not d.get('title'):             # not fetched yet, or Steam has nothing
            continue
        price = price_of(prices.get(r['appid']), d.get('coming'))
        if price is None and d.get('free') and not d.get('coming'):
            price = {'current': 0.0, 'currentStr': 'Free', 'regular': 0.0, 'regularStr': None,
                     'onSale': False, 'cutPct': 0, 'atHistoricalLow': False,
                     'historicalLowStr': None, 'currency': None, 'preorder': False}
        low = lows.get(str(r['appid']))
        price = with_low(price, low)
        currency = currency or (price or {}).get('currency')
        wishlist.append({'appid': r['appid'], 'title': d['title'],
                         'steamUrl': f"https://store.steampowered.com/app/{r['appid']}/",
                         'headerImage': storeinfo.HEADER.format(appid=r['appid']),
                         'comingSoon': bool(d.get('coming')),
                         **(d.get('release') or {}), 'dateAdded': r.get('added'),
                         'price': price,
                         **({'itadUrl': f"{ITAD_SITE}/steam/app/{r['appid']}/"}
                            if (low or {}).get('amount') is not None else {})})
    sale = [g['price'] for g in wishlist if (g['price'] or {}).get('onSale')]
    return {'schema': 1, 'region': cc, 'currency': currency or '', 'wishlist': wishlist,
            'upcoming': [], 'backlog': None, 'tonight': {},
            'radar': {'onSaleCount': len(sale),
                      'totalNow': round(sum(p['current'] for p in sale), 2),
                      'totalSavings': round(sum(p['regular'] - p['current'] for p in sale), 2)}}


# ---- the cache -------------------------------------------------------------------

def _read() -> dict:
    try:
        data = json.loads(path().read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) and data.get('v') == V else {}


def _answer(c: dict, stale: bool) -> dict:
    return {'data': c.get('data') or {}, 'fetched_at': c.get('fetched_at'), 'stale': stale,
            'error': c.get('error'), 'source': 'steam', 'itad': bool(c.get('itad')),
            'partial': c.get('partial') or None}


def summary(refresh_: bool = False, cache_only: bool = False, now: 'float | None' = None) -> dict:
    """What Deals shows: the cache when fresh, else refresh(). `cache_only`
    never asks the network (empty data when there is no cache)."""
    now = time.time() if now is None else now
    me = steamid()
    c = _read()
    if c.get('steamid') != me:
        c = {}
    if cache_only:
        return _answer(c, True)
    fresh = c and now - (c.get('fetched_at') or 0) < TTL and not c.get('partial')
    if c and not refresh_ and (fresh or now - (c.get('asked_at') or 0) < RETRY):
        return _answer(c, not fresh)
    return refresh(now)


def refresh(now: 'float | None' = None) -> dict:
    """Ask Steam (and ITAD with a key) and write the cache. A failure keeps
    the last good copy, records the error and is not retried for RETRY."""
    now = time.time() if now is None else now
    me = steamid()
    if not me:
        return {'data': {}, 'fetched_at': None, 'stale': True, 'source': 'steam', 'itad': False,
                'error': {'kind': 'no-account', 'message': "No Steam account found on this PC."}}
    cc = country()
    c = _read()
    if c.get('steamid') != me:
        c = {}
    key = itad_key()
    clock = time.monotonic
    started = clock()
    out = {**c, 'v': V, 'steamid': me, 'cc': cc, 'asked_at': now, 'error': None,
           'itad': bool(key)}
    try:
        rows = wishlist_rows(_json(WISHLIST.format(sid=me)))
        if rows is None:
            out.update(data=build([], out, {}, cc), fetched_at=now, partial=None,
                       error={'kind': 'private', 'message': PRIVATE})
        else:
            apps = out.setdefault('apps', {})
            todo = [r['appid'] for r in rows if _stale_detail(apps.get(str(r['appid'])), now)]
            done = 0
            for appid in todo:
                if clock() - started > DETAIL_BUDGET:
                    break
                got = _json(DETAILS.format(id=appid, cc=cc)).get(str(appid)) or {}
                d = _detail(got.get('data'), now) if got.get('success') else None
                apps[str(appid)] = d or {**(apps.get(str(appid)) or {}), 'at': now}
                done += 1
                if done % SAVE_EVERY == 0:                  # a timeout keeps what was fetched
                    out['apps'] = apps
                    _save(out)
            prices = {}
            ids = [r['appid'] for r in rows]
            for i in range(0, len(ids), BATCH):
                part = ids[i:i + BATCH]
                ans = _json(PRICES.format(ids=','.join(map(str, part)), cc=cc))
                for a in part:
                    got = ans.get(str(a)) or {}
                    po = (got.get('data') or {}) if got.get('success') else {}
                    if isinstance(po, dict) and isinstance(po.get('price_overview'), dict):
                        prices[a] = po['price_overview']
            if key:
                try:
                    _itad_lows(ids, cc, out, key, now)
                except (net.NetError, ValueError, AttributeError, TypeError) as e:  # lows are a bonus: keep the prices
                    out['itad_error'] = mask(e, key)
            out['apps'] = apps
            left = len(todo) - done
            have = sum(1 for r in rows if (apps.get(str(r['appid'])) or {}).get('title'))
            out.update(data=build(rows, out, prices, cc), fetched_at=now,
                       partial={'loaded': have, 'total': len(rows)} if left > 0 else None)
    except (net.NetError, ValueError, AttributeError, KeyError) as e:
        err = {'kind': 'net', 'message': "Couldn't ask Steam: " + mask(e, key)}
        out['error'] = err
    _save(out)
    return _answer(out, bool(out['error']))


def _save(out: dict) -> None:
    try:
        net.write_private(path(), out)
    except OSError:
        pass                                # asked again next time


def _stale_detail(d: 'dict | None', now: float) -> bool:
    if not isinstance(d, dict):
        return True
    if not d.get('title'):                  # Steam had nothing for it: ask again later
        return now - d.get('at', 0) >= RETRY
    return now - d.get('at', 0) >= (SOON_TTL if d.get('coming') else DETAIL_TTL)
