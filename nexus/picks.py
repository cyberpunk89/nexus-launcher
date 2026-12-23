"""Which game to put forward: Pick for me and its vibes, and the games a hero
banner features. No Qt."""

from datetime import datetime

from nexus import smart
from nexus.dupes import is_installed


# Pick for me's vibe chips (w-91): (key, chip label). Every key but 'any' is
# a smart rule (nexus/smart.py), so a chip only shows when that rule has games.
VIBES = (('any', "Any"), ('short', "Quick session"), ('coop', "Co-op"),
         ('unfinished', "Unfinished"), ('almost', "Almost done"), ('never', "Never played"))


def _pickable(games: list[dict]) -> list[dict]:
    """What a random pick may land on: installed, visible, finished, and
    not running or starting."""
    return [g for g in games if is_installed(g) and not g.get('hidden')
            and not g.get('incomplete') and not g.get('playing') and not g.get('launching')]


VIBE_LABELS = dict(VIBES)


def vibe_pools(games: list[dict], facts: dict | None, now: datetime | None = None,
               linux: bool = True) -> dict[str, list[dict]]:
    """{vibe: [games]} over what surprise_pick may pick, only the vibes with
    at least one game, 'any' first. Without facts (HowLongToBeat, store
    modes) there is no short, co-op or almost-done pool."""
    base = _pickable(games)
    if not base:
        return {}
    out = {'any': base}
    for key, _label in VIBES[1:]:
        hit = smart.games_for(f'smart:{key}', base, facts or {}, now, linux=linux)
        if hit:
            out[key] = hit
    return out


KICKER_TITLE_MAX = 24


def pick_kicker(vibe: str = 'any', pin_title: str | None = None) -> str:
    """The Stage's kicker over a pick: 'PICKED FOR YOU', plus the vibe
    ('PICKED FOR YOU · CO-OP'); over Pinned art it says the pin stays
    ('PICKED FOR YOU · HADES STAYS PINNED', the title cut at 24)."""
    if pin_title:
        t = pin_title if len(pin_title) <= KICKER_TITLE_MAX \
            else pin_title[:KICKER_TITLE_MAX - 1].rstrip() + "…"
        return f"PICKED FOR YOU  ·  {t.upper()} STAYS PINNED"
    if vibe in VIBE_LABELS and vibe != 'any':
        return f"PICKED FOR YOU  ·  {VIBE_LABELS[vibe].upper()}"
    return "PICKED FOR YOU"


def surprise_pick(games: list[dict], rng, recent=(), now: datetime | None = None):
    """"Surprise me": one installed, visible game that isn't running, picked
    at random — weighted toward games never played (×3) or not played for a
    month (×2) and favourites (×1.5), and never one of the `recent` picks
    while there's anything else. None when there's nothing to pick."""
    now = now or datetime.now()
    cands = _pickable(games)
    fresh = [g for g in cands if g.get('slug') not in recent] or cands
    if not fresh:
        return None

    def weight(g):
        w, lp = 1.0, g.get('last_played')
        if not lp:
            w *= 3
        else:
            try:
                if (now - datetime.fromisoformat(str(lp)[:19])).days >= 30:
                    w *= 2
            except ValueError:
                pass
        return w * (1.5 if g.get('favorite') else 1.0)
    return rng.choices(fresh, weights=[weight(g) for g in fresh])[0]


def featured_games(games: list[dict], n: int = 5) -> list[dict]:
    """What the hero shows: the game being played (or starting), then the
    most recently played, then a favourite, an update or something new — no repeats."""
    out: list[dict] = []
    taken: set[int] = set()              # by identity: a dict compare is deep and slow

    def add(g):
        if g is not None and id(g) not in taken and len(out) < n:
            out.append(g)
            taken.add(id(g))
    for g in games:
        if g.get('playing'):
            add(g)
    for g in games:                     # then one that's starting (Theatre pins it)
        if g.get('launching'):
            add(g)
    played = sorted((g for g in games if g.get('last_played')),
                    key=lambda g: g['last_played'], reverse=True)
    for g in played[:3]:
        add(g)
    add(next((g for g in games if g.get('favorite') and id(g) not in taken), None))
    add(next((g for g in games if g.get('update_pending') and id(g) not in taken), None))
    fresh = sorted((g for g in games if g.get('added_at') and id(g) not in taken),
                   key=lambda g: g['added_at'], reverse=True)
    for g in fresh:
        add(g)
    for g in played[3:]:
        add(g)
    return out
