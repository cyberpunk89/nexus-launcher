"""The Library's filters: one state, any number of values, live counts.

A state is `{group: [values]}`, e.g. `{'genre': ['RPG'], 'mode': ['coop']}`:
values of one group are alternatives (OR), groups narrow each other (AND). The
window's Filter panel, the sections of a sorted grid and "Save as shelf" all
read this module, so they cannot disagree. Pure functions over the library's
dicts and the facts index (nexus/facts.py); what a value means is
smart.facet_values, shared with the shelves you build. No Qt.

`show` is the one group that is always on: left empty it shows the games that
are neither hidden nor another store's copy of one that is shown."""

from datetime import datetime
import unicodedata

from . import smart
from .facts import NEXUS_GENRES, release_of, score_of, story_of

GROUPS = (('played', "Played"), ('progress', "Progress"), ('store', "Store"), ('mode', "Mode"),
          ('genre', "Genre"), ('length', "Length"), ('released', "Released"), ('score', "Score"),
          ('protondb', "ProtonDB"), ('yours', "Yours"), ('show', "Show"))
KEYS = tuple(k for k, _t in GROUPS)
SHOW = (('hidden', "Hidden games"), ('copies', "Copies in other stores"),
        ('update', "Update ready"), ('options', "With launch options"))
# How a value reads on its own, outside its group (the Quick row, the header).
ALONE = {('played', 'week'): "Played this week", ('played', 'month'): "Played this month",
         ('played', 'earlier'): "Played earlier", ('played', 'never'): "Not played yet",
         ('score', '90'): "Scored 90+", ('score', '80'): "Scored in the 80s",
         ('score', '70'): "Scored in the 70s", ('score', 'low'): "Scored under 70"}
_PLAIN = 'plain'                    # `show` with nothing chosen; never stored
_DULL = {('score', 'none'), ('score', 'low'), ('played', 'earlier')}    # poor suggestions


# ---- one game ----
def _shown_as(g: dict) -> tuple:
    if g.get('hidden'):
        return ('hidden',)
    if g.get('dup_of'):
        return ('copies',)
    return (_PLAIN, *(('update',) if g.get('update_pending') else ()),
            *(('options',) if g.get('launch_options') else ()))


def _values(key: str, g: dict, fact: dict | None, now: datetime) -> tuple:
    return _shown_as(g) if key == 'show' else smart.facet_values(key, g, fact, now)


def label(key: str, value: str, alone: bool = False) -> str:
    """A value's words; `alone`: without its group's heading beside it."""
    if alone and (key, value) in ALONE:
        return ALONE[key, value]
    if key == 'show':
        return dict(SHOW).get(value, value)
    return smart.facet_label(key, value)


# ---- the state ----
def clean(state) -> dict[str, list[str]]:
    """A saved state made safe: known groups and values, each value once."""
    out = {}
    for key in KEYS:
        vals = state.get(key) if isinstance(state, dict) else None
        known = dict(SHOW) if key == 'show' else None
        keep = []
        for v in vals if isinstance(vals, (list, tuple)) else ():
            ok = isinstance(v, str) and (v in known if known else smart.facet_known(key, v))
            if ok and v not in keep:
                keep.append(v)
        if keep:
            out[key] = keep
    return out


def toggle(state, key: str, value: str) -> dict[str, list[str]]:
    """The state with one value switched on or off (a new dict)."""
    vals = list((state or {}).get(key) or ())
    vals = [v for v in vals if v != value] if value in vals else [*vals, value]
    return clean({**(state or {}), key: vals})


def _groups(linux: bool) -> tuple:
    return KEYS if linux else tuple(k for k in KEYS if k != 'protondb')


def drop(state, key: str, value: str) -> dict[str, list[str]]:
    """The state without one value."""
    return toggle(state, key, value) if value in ((state or {}).get(key) or ()) else clean(state)


def words(state) -> list[str]:
    """The chosen values, each as it reads on its own."""
    return [label(k, v, alone=True) for k, vals in clean(state).items() for v in vals]


# The smart rules that say exactly what one value says.
_RULES = {'smart:coop': ('mode', 'coop'), 'smart:never': ('played', 'never'),
          'smart:almost': ('progress', 'almost'), 'smart:short': ('length', '5'),
          'smart:linux': ('protondb', 'platinum')}


def of_key(key) -> dict[str, list[str]]:
    """What the Library used to filter by (a status, a source chip, a smart
    or genre key) as a state; {} for one that has no value here."""
    key = str(key or '')
    if key in dict(SHOW):
        return {'show': [key]}
    if key in _RULES:
        group, value = _RULES[key]
        return {group: [value]}
    if key.startswith('genre:'):
        return clean({'genre': [key[len('genre:'):]]})
    if key in ('favorite', 'friends') or key.startswith(smart.COL):
        return clean({'yours': [key]})
    return clean({'store': [key]})


def from_library_state(st) -> dict[str, list[str]]:
    """library.json's saved filter. A file from before the panel has one
    status and one source chip instead (w-267)."""
    st = st if isinstance(st, dict) else {}
    if 'facets' in st:
        return clean(st['facets'])
    return {**of_key(st.get('status')), **of_key(st.get('chip'))}


def _wanted(state, linux: bool) -> dict[str, frozenset]:
    """What each chosen group lets in. A group this system doesn't offer
    never filters: nothing on screen would say so."""
    out = {k: frozenset(v) for k, v in (state or {}).items() if v and k in _groups(linux)}
    out.setdefault('show', frozenset((_PLAIN,)))
    return out


# ---- filtering and counting ----
def apply(games, facts, state, now: datetime | None = None, linux: bool = True) -> list[dict]:
    """The games the state leaves, in the order given."""
    now, facts, want = now or datetime.now(), facts or {}, _wanted(state, linux)
    return [g for g in games
            if all(not want[k].isdisjoint(_values(k, g, facts.get(g.get('slug')), now))
                   for k in want)]


def _tally(games, facts, state, now, linux):
    """(shown, total, {group: {value: [count, games in scope]}}) in one pass.
    A game counts in a group when every *other* chosen group lets it in, so a
    count is what the grid would hold with that value alone in its group."""
    facts, want = facts or {}, _wanted(state, linux)
    keys = _groups(linux)
    tally: dict[str, dict] = {k: {} for k in keys}
    shown = total = 0
    for g in games:
        fact = facts.get(g.get('slug'))
        vals = {k: _values(k, g, fact, now) for k in keys}
        out = [k for k in want if want[k].isdisjoint(vals[k])]
        here = 'show' not in out
        total += here
        shown += not out
        for k in keys:
            if not here and k != 'show':
                continue                            # a hidden game's genre is not on offer
            counts = not out or (len(out) == 1 and out[0] == k)
            for v in vals[k]:
                if v == _PLAIN:
                    continue
                cell = tally[k].setdefault(v, [0, 0])
                cell[0] += counts
                cell[1] += 1
    return shown, total, tally


def _in_order(key: str, cells: dict, collections=()) -> list[str]:
    """A group's values as they are listed; `collections`: yours, in your order."""
    if key == 'genre':                              # most of your games first
        return sorted(cells, key=lambda v: (-cells[v][1], NEXUS_GENRES.index(v)
                                            if v in NEXUS_GENRES else 99))
    if key == 'released':
        return sorted(cells, key=lambda v: '' if v == smart.OLD else v, reverse=True)
    if key == 'yours':                              # favourites, your collections, friends
        mine = [smart.COL + n for n in collections]
        return sorted(cells, key=lambda v: (v == 'friends', v != 'favorite',
                                            mine.index(v) if v in mine else len(mine), v.lower()))
    order = [v for v, _t in (SHOW if key == 'show' else smart.BANDS[key])]
    return sorted(cells, key=lambda v: (order.index(v) if v in order else len(order), v.lower()))


def counts(games, facts, state, now: datetime | None = None,
           linux: bool = True) -> dict[str, dict[str, int]]:
    """{group: {value: games it would leave}}, both in listed order: the values
    your games have, and the chosen ones. 0 is a value that leaves nothing."""
    tally = _tally(games, facts, state, now or datetime.now(), linux)[2]
    return _counted(tally, state)


def _counted(tally, state, collections=()) -> dict:
    out = {}
    for name in collections:                        # an empty one is listed too
        tally['yours'].setdefault(smart.COL + name, [0, 0])
    for k, cells in tally.items():
        for v in (state or {}).get(k) or ():
            cells.setdefault(v, [0, 0])
        if cells:
            out[k] = {v: cells[v][0] for v in _in_order(k, cells, collections)}
    return out


def suggest(games, facts, n: int = 6, now: datetime | None = None, state=None,
            linux: bool = True) -> list[tuple[str, str, int]]:
    """The values that split what is shown best, as (group, value, count): the
    nearer to half the better, at most two of a group, none already chosen."""
    now = now or datetime.now()
    shown, _total, tally = _tally(games, facts, state, now, linux)
    return _split_best(shown, _counted(tally, state), state, n)


def _split_best(shown, counted, state, n):
    rows = [(-min(c, shown - c), i, k, v, c)
            for i, (k, v, c) in enumerate((k, v, c) for k, vals in counted.items()
                                          for v, c in vals.items())
            if k != 'show' and not (state or {}).get(k) and 0 < c < shown and (k, v) not in _DULL]
    out, taken = [], {}
    for _s, _i, k, v, c in sorted(rows):
        if taken.get(k, 0) < 2 and len(out) < n:
            taken[k] = taken.get(k, 0) + 1
            out.append((k, v, c))
    return out


def panel(games, facts, state, now: datetime | None = None, linux: bool = True,
          collections=()) -> dict:
    """Everything the Filter panel draws, from one pass over the games.
    `collections`: all of yours, in your order."""
    shown, total, tally = _tally(games, facts, state, now or datetime.now(), linux)
    counted = _counted(tally, state, collections)
    return {'shown': shown, 'total': total,
            'quick': [(k, v, label(k, v, alone=True), c)
                      for k, v, c in _split_best(shown, counted, state, 6)],
            'groups': [{'key': k, 'label': t,
                        'values': [(v, label(k, v), c) for v, c in counted[k].items()]}
                       for k, t in GROUPS if k in counted]}


# ---- a filter as a shelf ----
def to_rules(state) -> list[dict]:
    """The state as rules of a user shelf (match all): the same games, but for
    `show`, which a shelf has no use for. One value of a kind the builder
    offers becomes its plain rule, which an older version reads too."""
    out = []
    plain = {'store': 'is', 'genre': 'is', 'protondb': 'is', 'mode': 'has'}
    for key, vals in clean(state).items():
        if key == 'show':
            continue
        if len(vals) == 1 and key in plain:
            out.append({'field': key, 'op': plain[key], 'value': vals[0]})
        elif vals == ['never']:
            out.append({'field': 'playtime', 'op': 'none', 'value': None})
        elif vals == ['favorite']:
            out.append({'field': 'favorite', 'op': 'yes', 'value': None})
        else:
            out.append({'field': key, 'op': 'in', 'value': vals})
    return out


# ---- the sections of a sorted grid ----
def letter_of(name: str) -> str:
    """The letter a name sorts under: its first letter, accents dropped
    ("Ōkami" is O), or # for a digit or anything else."""
    for ch in unicodedata.normalize('NFKD', (name or '').strip()):
        if unicodedata.combining(ch):
            continue
        up = ch.upper()
        return up if 'A' <= up <= 'Z' else '#'
    return '#'


def _by_date(iso, now, none) -> tuple[str, str]:
    t = smart._when(iso)
    if t is None:
        return none
    days = (now - t).total_seconds() / 86400
    if days <= smart.WEEK_DAYS:
        return "This week", "Week"
    if days <= smart.MONTH_DAYS:
        return "This month", "Month"
    return ("Earlier this year", "Year") if t.year == now.year else ("Longer ago", "Older")


def _banded(value, bands, none) -> tuple[str, str]:
    if not value or value < 0:
        return none
    return next((text, short) for least, text, short in bands if value >= least)


_HOURS = ((100, "Over 100 h", "100 h"), (20, "20–100 h", "20 h"), (5, "5–20 h", "5 h"),
          (0, "Under 5 h", "<5 h"))
_SIZES = ((100, "Over 100 GB", "100 GB"), (50, "50–100 GB", "50 GB"), (10, "10–50 GB", "10 GB"),
          (0, "Under 10 GB", "<10 GB"))


def _section(order, g, fact, now) -> tuple[str, str]:
    if order == 'played':
        never = smart.played_band(g, now) == 'never'
        return _by_date(g.get('last_played'), now,
                        ("Not played yet", "New") if never else ("Longer ago", "Older"))
    if order == 'added':
        return _by_date(g.get('added_at'), now, ("Date unknown", "?"))
    if order == 'most':
        return _banded((g.get('playtime_minutes') or 0) / 60, _HOURS, ("No play time yet", "New"))
    if order == 'size':
        return _banded((g.get('disk_bytes') or 0) / 1e9, _SIZES, ("Size unknown", "?"))
    if order == 'release':                          # this decade by year, then by decade
        year = str(release_of(fact or {}) or '')[:4]
        if not year.isdigit():
            return "Release date unknown", "?"
        if int(year) >= now.year // 10 * 10:
            return year, year
        text = smart.facet_label('released', smart.decade(int(year)))
        return text, text.replace("Before ", "<")
    if order == 'score':
        band = smart.score_band(score_of(fact or {}))
        text = smart.facet_label('score', band)
        return text, "?" if band == 'none' else text.replace("Under ", "<")
    if order == 'length':                           # story_of, as the sort: online games too
        hours = story_of(fact or {})
        if hours is None:
            return "Length unknown", "?"
        text = smart.facet_label('length', smart.length_band(hours))
        return text, text.replace("Under ", "<")
    letter = letter_of(g.get('display_name') or g.get('slug') or '')
    return letter, letter


def sections(order: str, games, facts=None, now: datetime | None = None
             ) -> list[tuple[str, str, int]]:
    """Where a grid sorted by `order` (categories.sort_games) gets a heading:
    [(heading, short name for the index, index of its first game)]."""
    now, facts, out = now or datetime.now(), facts or {}, []
    for i, g in enumerate(games):
        text, short = _section(order, g, facts.get(g.get('slug')), now)
        if not out or out[-1][0] != text:
            out.append((text, short, i))
    return out
