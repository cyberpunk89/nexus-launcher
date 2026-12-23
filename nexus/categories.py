"""Library categories: every way the Library groups your games (a smart
rule, a genre, your favourites, a collection, a shelf you built, a store),
as one model the category page, Browse and Theatre share. Pure functions
over plain dicts, no Qt (Theatre and the Ribbon import it too).

Keys: the smart keys of nexus/smart.py (`smart:<rule>`, `genre:<name>`,
`user:<id>`) plus six of its own, which never start like a smart key:
`fav` (your favourites), `col:<name>` (a collection; the name may hold
':', so it is everything after the prefix), `src:<source>` (a store), and
`dev:<id>` / `pub:<id>` (a studio, kinds 'developer' / 'publisher'), and
`era:<decade>` (the games of a decade; only while PrefsView.eras is on: a
theme event's `era_shelf` knob).
Play together's `friends:` keys stay a filter, not a category.

Studios (w-112), from the facts index's `developers` / `publishers`:
- `studio_name(raw)` is the name shown: company suffixes stripped (Inc.,
  Ltd., Co., LLC, S.A., ...), a few known aliases merged (ALIASES).
  `studio_id(raw)` is that name case-folded: what a key holds, so CAPCOM,
  Capcom and CAPCOM Co., Ltd. are one studio. `studio_key(role, raw)`
  builds the key (role 'dev' or 'pub'); `studio_switch(key)` is the same
  studio's other role (the studio page's Developer / Publisher switch; it
  may be no category). `raw_names(cat, facts)` lists the credits that
  merged into one ("Merged: ...").
- The `studios` group (after Genres, before Stores) lists developers by
  default (STUDIO_DEFAULT; `categories(..., studios='pub')` for
  publishers), most games first. A studio needs STUDIO_MIN games for the
  hub and a page (keep_empty keeps an open page or a pin), smart.MIN_GAMES
  for a Browse row, and Browse shows at most CAPS['studios'] rows."""

import functools
import math
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime

from . import smart
from .facets import letter_of
from .facts import NEXUS_GENRES, release_of, score_of, story_of, year_of
from .icons import COLLECTION_ICONS, ICONS
from .smart import USER

FAV, COL, SRC = 'fav', 'col:', 'src:'
DEV, PUB = 'dev:', 'pub:'
ERA = 'era:'
ERA_FIRST = smart.DECADE_FIRST             # everything older is one category, `era:old`
STUDIO_KINDS = ('developer', 'publisher')
STUDIO_DEFAULT = 'dev'       # the studios group lists developers unless told 'pub'
STUDIO_MIN = 2               # games a studio needs for the hub and a page
STORE_KEYS = tuple(k for k, _t in smart.STORES)
# The groups, in the order every place shows them.
GROUPS = (('for_you', "For you"), ('yours', "Yours"), ('eras', "Decades"),
          ('genres', "Genres"),
          ('studios', "Studios"), ('stores', "Stores"))
# The Library's sort keys (SORT_MENU gives their words); w-265 added the facts ones.
SORTS = ('played', 'name', 'most', 'added', 'size', 'release', 'score', 'length')
VIEWS = ('rows', 'grid', 'list')
ROW_CAP = 20                 # tiles in one row of a page's Rows view (and of Browse)
# Browse shows at most this many rows of a group (the rest: the hub).
CAPS = {'for_you': 6, 'genres': 6, 'studios': 6}
# For you rules the Library's first view already answers (its This week and
# Not played yet sections), so they are not offered next to it.
READY_REPEATS = ('smart:continue', 'smart:never')
SHORTCUTS = 8                # cards under the first view (shortcuts())
# The All categories hub's place key: never a category (is_key is False).
HUB = 'all'
PIN_MAX = 6                  # pinned categories (tabs in the Library)

# Glyphs (nexus/icons.py names): the smart rules and stores from ICONS, the
# genres from the collection icons.
RULE_GLYPH = {'continue': 'history', 'unfinished': 'timer', 'almost': 'medal',
              'never': 'sparkles', 'short': 'clock', 'coop': 'friends', 'early': 'wrench',
              'linux': 'proton', 'owned': 'download'}
GENRE_GLYPH = {'Action': 'zap', 'Adventure': 'map', 'RPG': 'swords', 'Strategy': 'brain',
               'Shooter': 'crosshair', 'Simulation': 'castle', 'Racing': 'car',
               'Sports': 'trophy', 'Puzzle': 'puzzle', 'Platformer': 'gamepad-2',
               'Horror': 'ghost', 'Indie': 'heart'}
STORE_GLYPH = {'nexus': 'folder', 'steam': 'steam', 'heroic': 'wine', 'epic': 'library',
               'gog': 'library'}
STUDIO_GLYPH = {'developer': COLLECTION_ICONS['users'], 'publisher': COLLECTION_ICONS['rocket']}
# Each group's glyph character (Browse's jump chips).
GROUP_GLYPH = {'for_you': ICONS['sparkles'], 'yours': ICONS['star'],
               'eras': ICONS['history'], 'genres': ICONS['grid'],
               'studios': COLLECTION_ICONS['users'], 'stores': ICONS['folder']}


@dataclass(frozen=True)
class PrefsView:
    """What the model needs from library.json and the platform, as plain
    values: collection names in order, their looks ({name: {'icon',
    'color'}}), your shelves (smart.clean_shelf dicts), whether repacks are
    on (config), whether Heroic is (features.has('heroic')) and whether games
    are grouped by decade."""
    collections: tuple = ()
    looks: dict = field(default_factory=dict)
    shelves: tuple = ()
    repacks: bool = True
    heroic: bool = False
    eras: bool = False


@dataclass(frozen=True)
class Category:
    key: str
    kind: str                 # smart, genre, fav, collection, shelf, store, developer, publisher, era
    title: str
    tip: str
    glyph: str                # the glyph character
    color: str | None         # an accent key (a coloured collection), else None
    games: tuple = ()


@dataclass(frozen=True)
class Group:
    key: str
    title: str
    cats: tuple = ()
    more: int = 0             # Browse: rows past the group's cap (in the hub)


@dataclass(frozen=True)
class Cut:
    key: str
    title: str
    glyph: str
    count: int


@dataclass(frozen=True)
class Stats:
    count: int
    minutes: int
    finished: int             # at least smart.DONE_AT of the main story
    bytes: int


@dataclass(frozen=True)
class StudioFacts:
    """A studio page's numbers (w-114): your games it developed and
    published (both roles, over the pool), the first and last release year
    of the page's games ((first, last), or () when none is known) and the
    credits that merged into it (raw_names)."""
    developed: int
    published: int
    years: tuple = ()
    names: tuple = ()


_PREFIX_KINDS = (('smart:', 'smart'), ('genre:', 'genre'), (USER, 'shelf'),
                 (COL, 'collection'), (SRC, 'store'), (DEV, 'developer'),
                 (PUB, 'publisher'), (ERA, 'era'))


def kind_of(key) -> str | None:
    """'smart', 'genre', 'shelf', 'fav', 'collection', 'store', 'developer',
    'publisher' or 'era'; None for anything else (a Play together key, a bad one)."""
    if not isinstance(key, str):
        return None
    if key == FAV:
        return 'fav'
    for prefix, kind in _PREFIX_KINDS:
        if key.startswith(prefix) and len(key) > len(prefix):
            return kind
    return None


def is_key(key) -> bool:
    return kind_of(key) is not None


def is_page_key(key) -> bool:
    """A place the Library can show: a category, or the hub."""
    return key == HUB or is_key(key)


def collection_name(key) -> str | None:
    """The collection a `col:` key names (never split on ':')."""
    return key[len(COL):] if kind_of(key) == 'collection' else None


def from_chip(chip) -> str | None:
    """The category a Library chip stands for ("See all" on a source row,
    the ★ chip, a collection chip); None for All, Not installed, Friends."""
    if chip == 'favorite':
        return FAV
    if kind_of(chip) == 'collection':
        return chip
    if chip in STORE_KEYS:
        return SRC + chip
    return None


def _name(g: dict) -> str:
    """The sort key by name (the Library's)."""
    return (g.get('display_name') or g.get('slug') or '').lower()


def _by_played(games) -> tuple:
    """Most recently played first, then by name."""
    out = sorted(games, key=_name)
    out.sort(key=lambda g: g.get('last_played') or '', reverse=True)
    return tuple(out)


def _store_label(src: str) -> str:
    return dict(smart.STORES).get(src, src)


def _store_ok(src: str, prefs: PrefsView) -> bool:
    if src == 'nexus':
        return prefs.repacks
    if src == 'heroic':
        return prefs.heroic
    return src in STORE_KEYS


# ---- studios ----
# Company suffixes, stripped from the end (repeatedly: "Co., Ltd.").
_SUFFIX = re.compile(r'[\s,]+(inc|ltd|co|llc|l\.l\.c|s\.a|corp|corporation|limited|gmbh)'
                     r'\.?\s*$', re.IGNORECASE)
# Known spellings of one studio, by the folded name after the suffixes go.
ALIASES = {'warner bros. interactive entertainment': 'Warner Bros. Games',
           'warner bros. games': 'Warner Bros. Games', 'wb games': 'Warner Bros. Games',
           'monolith productions': 'Monolith Productions', 'capcom': 'Capcom'}
_ROLE_FIELD = {'dev': 'developers', 'pub': 'publishers'}
_ROLE_PREFIX = {'dev': DEV, 'pub': PUB}
_KIND_ROLE = {'developer': 'dev', 'publisher': 'pub'}


@functools.lru_cache(maxsize=8192)
def _studio_name(raw: str) -> str:
    name = ' '.join(raw.split())
    while True:
        cut = _SUFFIX.sub('', name).rstrip(' ,')
        if not cut or cut == name:
            break
        name = cut
    return ALIASES.get(name.casefold(), name)


def studio_name(raw) -> str:
    """The studio name shown for a credit: whitespace tidied, company
    suffixes stripped (never down to nothing), a known alias merged. ''
    for no name. Memoised (a pure function of the string; the library asks
    for every credit on every refresh)."""
    return _studio_name(raw) if isinstance(raw, str) else ''


@functools.lru_cache(maxsize=8192)
def _studio_id(raw: str) -> str:
    return _studio_name(raw).casefold()


def studio_id(raw) -> str:
    """What a studio key holds: studio_name, case-folded."""
    return _studio_id(raw) if isinstance(raw, str) else ''


def studio_key(role, raw) -> str | None:
    """`dev:<id>` or `pub:<id>` for a credit; None for no name or a role
    other than 'dev' / 'pub'."""
    sid = studio_id(raw)
    return _ROLE_PREFIX[role] + sid if role in _ROLE_PREFIX and sid else None


def studio_switch(key) -> str | None:
    """The same studio in the other role (dev: <-> pub:); None for a key
    that is no studio."""
    kind = kind_of(key)
    if kind == 'developer':
        return PUB + key[len(DEV):]
    if kind == 'publisher':
        return DEV + key[len(PUB):]
    return None


def _credits(g: dict, facts, role: str) -> list:
    names = ((facts or {}).get(g.get('slug')) or {}).get(_ROLE_FIELD[role]) or ()
    return [n for n in names if isinstance(n, str)] if isinstance(names, (list, tuple)) else []


def _studio_counts(games, facts, role: str) -> dict:
    """{studio id: (games, the name shown most)}, each game counted once."""
    count: dict[str, int] = {}
    shown: dict[str, dict[str, int]] = {}
    for g in games:
        for sid in {studio_id(n) for n in _credits(g, facts, role)} - {''}:
            count[sid] = count.get(sid, 0) + 1
        for n in _credits(g, facts, role):
            if (sid := studio_id(n)):
                names = shown.setdefault(sid, {})
                names[studio_name(n)] = names.get(studio_name(n), 0) + 1
    return {sid: (n, min(shown[sid], key=lambda x: (-shown[sid][x], x)))
            for sid, n in count.items()}


def _studio_index(games, facts, role: str) -> dict:
    """{studio id: [games]} for one role, in one pass (each game once per
    studio, in the order given)."""
    out: dict[str, list] = {}
    for g in games:
        for sid in dict.fromkeys(studio_id(n) for n in _credits(g, facts, role)):
            if sid:
                out.setdefault(sid, []).append(g)
    return out


def studio_counts(games, facts) -> dict:
    """{studio key: how many of `games` it credits}, both roles, in one
    pass per role (a game page's studio chips ask this, not category())."""
    return {_ROLE_PREFIX[role] + sid: len(hit) for role in ('dev', 'pub')
            for sid, hit in _studio_index(games, facts, role).items()}


def _studio_category(role: str, sid: str, hit, facts) -> Category:
    """A studio's Category over its games `hit` (last played first)."""
    hit = _by_played(hit)
    kind = 'developer' if role == 'dev' else 'publisher'
    names = _studio_counts(hit, facts, role).get(sid)
    title = names[1] if names else sid
    tip = f"Games developed by {title}" if role == 'dev' else f"Games published by {title}"
    return Category(_ROLE_PREFIX[role] + sid, kind, title, tip, STUDIO_GLYPH[kind], None, hit)


def raw_names(cat: Category, facts) -> list[str]:
    """The credits, as the facts index spells them, that merged into this
    studio (sorted); [] for a category that is no studio."""
    role = _KIND_ROLE.get(cat.kind)
    if role is None:
        return []
    sid = cat.key[len(_ROLE_PREFIX[role]):]
    return sorted({n for g in cat.games for n in _credits(g, facts, role)
                   if studio_id(n) == sid})


# ---- decades ----
def era_key(fact) -> str | None:
    """The `era:` key of a game's release year, None when it isn't known."""
    y = year_of(fact)
    if y is None:
        return None
    return f'{ERA}{y // 10 * 10}' if y >= ERA_FIRST else f'{ERA}old'


def _era_words(key: str) -> tuple[str, str] | None:
    """(title, tip) of an `era:` key, None for one that isn't a decade."""
    era = key[len(ERA):]
    if era == 'old':
        return f"Before {ERA_FIRST}", f"Games that came out before {ERA_FIRST}"
    if not re.fullmatch(r'[12]\d\d0', era) or int(era) < ERA_FIRST:
        return None
    return f"{era}s", f"Games that came out from {era} to {int(era) + 9}"


def category(key, games, facts, prefs: PrefsView, linux: bool = False, friends=None,
             now: datetime | None = None, keep_empty: bool = False,
             index: dict | None = None) -> Category | None:
    """One category over `games` (the pool the caller shows: not hidden, no
    duplicates, the owned segment applied). None for a key that isn't one,
    or has no game, except a shelf you built (its page says it is empty).
    `keep_empty`: an open page keeps a category whose games all left (a
    genre before the facts index has filled), still None for a bad key.
    `index`: {role: _studio_index(...)} over the same games, so a caller
    asking for many studios scans the games once, not once per studio."""
    kind = kind_of(key)
    if kind is None:
        return None
    facts = facts or {}
    now = now or datetime.now()
    title = tip = glyph = ''
    color = None
    if kind == 'smart':
        rule = key[len('smart:'):]
        if key not in smart.rule_keys(linux):
            return None
        hit = smart.games_for(key, games, facts, now, linux, friends)
        title, tip, glyph = smart.label(key), smart.tip(key), ICONS[RULE_GLYPH[rule]]
    elif kind == 'genre':
        name = key[len('genre:'):]
        if name not in NEXUS_GENRES:             # not one the facts index gives
            return None
        hit = smart.games_for(key, games, facts, now, linux, friends)
        title, tip = name, smart.tip(key)
        glyph = COLLECTION_ICONS.get(GENRE_GLYPH.get(name, ''), ICONS['grid'])
    elif kind == 'shelf':
        shelf = smart.find_user(list(prefs.shelves), key)
        if shelf is None or shelf.get('removed'):
            return None
        hit = smart.user_games(shelf, games, facts, now, friends)
        title, tip, glyph = smart.title_of(shelf), smart.describe(shelf), ICONS['sparkles']
    elif kind == 'fav':
        hit = _by_played(g for g in games if g.get('favorite'))
        title, tip, glyph, color = "Favourites", "Your favourites", ICONS['star'], 'gold'
    elif kind == 'collection':
        name = collection_name(key)
        if name not in prefs.collections:
            return None
        hit = _by_played(g for g in games if name in (g.get('collections') or ()))
        look = prefs.looks.get(name) or {}
        title, tip = name, "Your collection"
        glyph = COLLECTION_ICONS.get(look.get('icon'), COLLECTION_ICONS['bookmark'])
        color = look.get('color') or None
    elif kind in STUDIO_KINDS:
        role = _KIND_ROLE[kind]
        sid = key[len(_ROLE_PREFIX[role]):]
        if index is not None and role in index:
            hit = index[role].get(sid, [])
        else:
            hit = _studio_index(games, facts, role).get(sid, [])
        if len(hit) < STUDIO_MIN and not keep_empty:
            return None
        return _studio_category(role, sid, hit, facts)
    elif kind == 'era':
        words = _era_words(key) if prefs.eras else None
        if words is None:
            return None
        hit = _by_played(g for g in games if era_key(facts.get(g.get('slug'))) == key)
        (title, tip), glyph = words, GROUP_GLYPH['eras']
    else:
        src = key[len(SRC):]
        if not _store_ok(src, prefs):
            return None
        hit = _by_played(g for g in games if g.get('source', 'nexus') == src)
        title = _store_label(src)
        tip = "Games Nexus installed" if src == 'nexus' else f"Your games from {title}"
        glyph = ICONS[STORE_GLYPH[src]]
    if not hit and kind != 'shelf' and not keep_empty:
        return None
    return Category(key, kind, title, tip, glyph, color, tuple(hit))


def _keys(games, facts, prefs: PrefsView, linux: bool,
          studios: str = STUDIO_DEFAULT) -> list[tuple[str, list[str]]]:
    genres = sorted(_genre_counts(games, facts).items(),
                    key=lambda kv: (-kv[1], NEXUS_GENRES.index(kv[0])))
    role = studios if studios in _ROLE_PREFIX else STUDIO_DEFAULT
    found = sorted(((sid, n) for sid, (n, _name) in _studio_counts(games, facts, role).items()
                    if n >= STUDIO_MIN), key=lambda kv: (-kv[1], kv[0]))
    return [('for_you', smart.rule_keys(linux)),
            ('yours', [FAV] + [COL + n for n in prefs.collections]
             + [USER + s['id'] for s in prefs.shelves if not s.get('removed')]),
            ('eras', _era_keys(games, facts) if prefs.eras else []),
            ('genres', [f'genre:{name}' for name, _n in genres]),
            ('studios', [_ROLE_PREFIX[role] + sid for sid, _n in found]),
            ('stores', [SRC + k for k in STORE_KEYS])]


def _era_keys(games, facts) -> list[str]:
    """The decades with a game, oldest first."""
    found = {era_key((facts or {}).get(g.get('slug'))) for g in games} - {None}
    return sorted(found, key=lambda k: (k != ERA + 'old', k))


def _genre_counts(games, facts) -> dict:
    count: dict[str, int] = {}
    for g in games:
        for genre in ((facts or {}).get(g.get('slug')) or {}).get('genres') or ():
            if genre in NEXUS_GENRES:
                count[genre] = count.get(genre, 0) + 1
    return count


def categories(games, facts, prefs: PrefsView, linux: bool = False, friends=None,
               now: datetime | None = None, studios: str = STUDIO_DEFAULT) -> list[Group]:
    """Every category with a game (and your shelves, even empty), grouped:
    For you (the smart rules), Yours (favourites, collections, shelves),
    Decades (oldest first, only with prefs.eras), Genres (most games first),
    Studios (developers, or publishers with
    studios='pub'; STUDIO_MIN games, most first), Stores. Empty groups are
    left out."""
    now = now or datetime.now()
    titles = dict(GROUPS)
    role = studios if studios in _ROLE_PREFIX else STUDIO_DEFAULT
    index = {role: _studio_index(games, facts, role)}
    out = []
    for gkey, keys in _keys(games, facts, prefs, linux, studios):
        cats = [c for c in (category(k, games, facts, prefs, linux, friends, now, index=index)
                            for k in keys) if c is not None]
        if cats:
            out.append(Group(gkey, titles[gkey], tuple(cats)))
    return out


def any_category(games, facts, prefs: PrefsView, linux: bool = False, friends=None,
                 now: datetime | None = None, studios: str = STUDIO_DEFAULT) -> bool:
    """Whether categories() would list anything: stops at the first category
    (the hub asks this to decide if it opens; building every group for it
    cost as much as the page itself)."""
    now = now or datetime.now()
    index: dict = {}
    for _gkey, keys in _keys(games, facts, prefs, linux, studios):
        for k in keys:
            if category(k, games, facts, prefs, linux, friends, now, index=index) is not None:
                return True
    return False


_MIN_KINDS = ('smart', 'genre') + STUDIO_KINDS


def shortcuts(groups, pins=(), hidden=(), cap: int = SHORTCUTS) -> list:
    """The few categories worth a card under the Library's first view
    (w-269), out of `groups` (categories()): your pins, Favourites, your
    collections, then the first three For you rules it doesn't repeat. Only
    ones with a game, none you hid, each once."""
    by_key = {c.key: c for g in groups for c in g.cats if c.games}
    hidden = set(hidden or ()) | set(READY_REPEATS)
    keys = [*pins, *(k for k, c in by_key.items() if c.kind in ('fav', 'collection')),
            *[k for k, c in by_key.items() if c.kind == 'smart' and k not in hidden][:3]]
    return [by_key[k] for k in dict.fromkeys(keys) if k in by_key and k not in hidden][:cap]


def browse(groups, hidden=(), caps=None, rows: bool = False) -> list[Group]:
    """What Browse shows of `groups` (categories()): none of the `hidden`
    keys, a smart rule, genre or studio only with smart.MIN_GAMES games, at most
    `caps[group]` rows (CAPS by default; `more` counts the rest), empty
    groups left out. The groups given are not changed: the hub shows them
    all. `rows`: every category gets a row of its own (Theatre), so a decade
    needs smart.MIN_GAMES too; on a card one game is enough."""
    caps = CAPS if caps is None else caps
    hidden = set(hidden or ())
    least = _MIN_KINDS + (('era',) if rows else ())
    out = []
    for g in groups:
        cats = [c for c in g.cats if c.key not in hidden
                and (c.kind not in least or len(c.games) >= smart.MIN_GAMES)]
        cap = caps.get(g.key)
        more = 0
        if cap is not None and len(cats) > cap:
            cats, more = cats[:cap], len(cats) - cap
        if cats:
            out.append(Group(g.key, g.title, tuple(cats), more))
    return out


def lookup(groups, key) -> Category | None:
    return next((c for g in groups for c in g.cats if c.key == key), None)


# ---- pinned categories (tabs) ----
def clean_pins(raw) -> list[str]:
    """library.json's category_pins as a list of category keys: bad ones
    and repeats dropped, at most PIN_MAX, in the order given."""
    if not isinstance(raw, (list, tuple)):
        return []
    out: list[str] = []
    for key in raw:
        if is_key(key) and key not in out:
            out.append(key)
    return out[:PIN_MAX]


def _live_count(pins, live) -> int:
    return len(pins) if live is None else sum(1 for k in pins if k in live)


def pin_state(pins, key, live=None) -> str:
    """'on' (pinned), 'off', or 'full' (not pinned and no room left).
    `live`: the pinned keys that are a category now (pinned()); a pin
    outside it is kept but takes no place. None: every pin counts."""
    if key in pins:
        return 'on'
    return 'full' if _live_count(pins, live) >= PIN_MAX else 'off'


def toggle_pin(pins, key, live=None) -> list[str]:
    """Pins with `key` unpinned or pinned last (a new list); unchanged when
    the live pins are full or the key isn't a category. Pinning with no
    room left drops pins that aren't live (the oldest first)."""
    out = list(pins)
    if key in out:
        out.remove(key)
        return out
    if not is_key(key) or pin_state(out, key, live) == 'full':
        return out
    while len(out) >= PIN_MAX:
        out.remove(next(k for k in out if live is not None and k not in live))
    out.append(key)
    return out


def pinned(pins, games, facts, prefs: PrefsView, linux: bool = False, friends=None,
           now: datetime | None = None) -> list[Category]:
    """The pinned categories over `games`, in pin order, for the tabs
    (desktop, Theatre) and the Ribbon alike. One with no games now is kept
    (its page says so); a key that is no category here (a collection
    deleted, a store that's off) is skipped and stays in the pins. A row
    hidden from Browse is still a pin."""
    now = now or datetime.now()
    return [c for c in (category(k, games, facts, prefs, linux, friends, now, keep_empty=True)
                        for k in pins) if c is not None]


# ---- what a category page shows ----
def stats(cat: Category, facts) -> Stats:
    """The page's story line: games, minutes played, finished (at least
    smart.DONE_AT of the main story), bytes on disk."""
    facts = facts or {}
    games = cat.games
    done = sum(1 for g in games
               if (smart.progress(g, facts.get(g.get('slug'))) or 0) >= smart.DONE_AT)
    size = sum(b for g in games if isinstance(b := g.get('disk_bytes'), (int, float))
               and not isinstance(b, bool) and b > 0)
    return Stats(len(games), sum(g.get('playtime_minutes') or 0 for g in games), done,
                 int(size))


def lead(cat: Category) -> dict | None:
    """The game played last (Continue <game>), or None when none was."""
    played = [g for g in cat.games if g.get('last_played')]
    return max(played, key=lambda g: g['last_played']) if played else None


def covers(cat: Category, n: int = 6) -> list[dict]:
    """The games whose covers make the header: last played first, then the
    newest added, then by name."""
    out = sorted(cat.games, key=_name)
    out.sort(key=lambda g: g.get('added_at') or '', reverse=True)
    out.sort(key=lambda g: g.get('last_played') or '', reverse=True)
    return out[:max(0, n)]


def cuts(cat: Category, facts, linux: bool = False, now: datetime | None = None) -> list[Cut]:
    """The smart rules that split this category (its chips): each rule with
    some but not all of its games, never the category's own key."""
    now = now or datetime.now()
    out = []
    for key in smart.rule_keys(linux):
        if key == cat.key:
            continue
        n = len(smart.games_for(key, list(cat.games), facts or {}, now, linux))
        if 0 < n < len(cat.games):
            out.append(Cut(key, smart.label(key), ICONS[RULE_GLYPH[key[len('smart:'):]]], n))
    return out


def related(cat: Category, groups, n: int = 4) -> list[Category]:
    """More like this: the categories sharing the most of this one's games
    (shared / together), another kind before the same kind on a tie, then
    in group order. Stores are left out (every game is in one)."""
    mine = {g.get('slug') for g in cat.games}
    scored = []
    for i, c in enumerate(c for g in groups for c in g.cats):
        if c.key == cat.key or c.kind == 'store':
            continue
        theirs = {g.get('slug') for g in c.games}
        shared = len(mine & theirs)
        if shared:
            scored.append((-shared / len(mine | theirs), c.kind == cat.kind, i, c))
    scored.sort(key=lambda t: t[:3])
    return [t[3] for t in scored[:max(0, n)]]


def cover_tag(rule, g: dict, fact: dict | None) -> tuple[str, float | None] | None:
    """The line a cover carries in a smart row: "2 h left" with how far you
    are (0-1) in Almost finished, "~12 h story" in Never played; nothing
    elsewhere or when the story length is unknown (or there is no story)."""
    if rule not in ('smart:almost', 'smart:never'):
        return None
    main = smart.main_hours(fact)
    if main is None:
        return None
    if rule == 'smart:never':
        return f"~{max(1, round(main))} h story", None
    played = (g.get('playtime_minutes') or 0) / 60
    return f"{max(1, math.ceil(main - played))} h left", min(1.0, played / main)


def studios_for(cat: Category, groups, n: int = 6) -> list[tuple[Category, int]]:
    """The studios behind this category's games: the categories of the
    group with key 'studios' (developers and publishers) that share games
    with it, most shared first, as (studio, shared). Nothing while that
    group does not exist."""
    mine = {g.get('slug') for g in cat.games}
    scored = []
    for grp in groups:
        if grp.key != 'studios':
            continue
        for i, c in enumerate(grp.cats):
            if c.key == cat.key:
                continue                 # a studio's page does not list itself
            shared = len(mine & {g.get('slug') for g in c.games})
            if shared:
                scored.append((-shared, i, c, shared))
    scored.sort(key=lambda t: t[:2])
    return [(c, shared) for _a, _i, c, shared in scored[:max(0, n)]]


# ---- what a studio's page shows (w-114) ----
def _studio_id_of(cat: Category) -> tuple[str, str] | None:
    role = _KIND_ROLE.get(cat.kind)
    return (role, cat.key[len(_ROLE_PREFIX[role]):]) if role else None


def studio_facts(cat: Category, games, facts) -> StudioFacts:
    """The studio page's numbers: of `games` (the pool), how many this
    studio developed and published, the release years of the page's games,
    the credits merged into it."""
    facts = facts or {}
    rs = _studio_id_of(cat)
    if rs is None:
        return StudioFacts(0, 0)
    sid = rs[1]
    n = {role: sum(1 for g in games if sid in {studio_id(x) for x in _credits(g, facts, role)})
         for role in ('dev', 'pub')}
    years = [y for g in cat.games if (y := year_of(facts.get(g.get('slug')))) is not None]
    return StudioFacts(n['dev'], n['pub'], (min(years), max(years)) if years else (),
                       tuple(raw_names(cat, facts)))


def studio_years(cat: Category, facts) -> list[tuple[int, list[dict]]]:
    """The page's games by release year (oldest first), each year's most
    played first; a game with no known year is left out."""
    facts = facts or {}
    by: dict[int, list] = {}
    for g in cat.games:
        y = year_of(facts.get(g.get('slug')))
        if y is not None:
            by.setdefault(y, []).append(g)
    out = []
    for y in sorted(by):
        gs = sorted(by[y], key=_name)
        gs.sort(key=lambda g: g.get('playtime_minutes') or 0, reverse=True)
        out.append((y, gs))
    return out


def other_studios(cat: Category, games, facts, n: int = 6) -> list[tuple[Category, int]]:
    """Other studios you play, in the page's role: each with STUDIO_MIN of
    `games` (the pool), never this one, the most minutes played first, as
    (studio, minutes)."""
    rs = _studio_id_of(cat)
    if rs is None or n <= 0:
        return []
    role, me = rs
    scored = []
    for sid, hit in _studio_index(games, facts, role).items():
        if sid == me or len(hit) < STUDIO_MIN:
            continue
        mins = sum(g.get('playtime_minutes') or 0 for g in hit)
        scored.append((-mins, sid, hit, mins))
    scored.sort(key=lambda t: t[:2])
    return [(_studio_category(role, sid, hit, facts), mins)
            for _m, sid, hit, mins in scored[:n]]


def credit_line(fact) -> str:
    """A game card's line on a studio page: "Developed by A, B · 2023",
    else "Published by X · 2023", else the year, else ''."""
    fact = fact if isinstance(fact, dict) else {}
    year = year_of(fact)
    for field_, word in (('developers', "Developed by"), ('publishers', "Published by")):
        raw = fact.get(field_)
        names = [n for n in raw if isinstance(n, str)] if isinstance(raw, (list, tuple)) else []
        shown = list(dict.fromkeys(studio_name(x) for x in names if studio_name(x)))
        if shown:
            line = f"{word} {', '.join(shown)}"
            return f"{line} · {year}" if year else line
    return str(year) if year else ''


# Every sort menu's words and keys, in menu order (the Library, category
# pages, Theatre's category sheet).
SORT_MENU = (("Recently played", 'played'), ("Name", 'name'), ("Most played", 'most'),
         ("Recently added", 'added'), ("Size on disk", 'size'),
         ("Release date", 'release'), ("Critic score", 'score'), ("Story length", 'length'))


# Sorts read from the facts index: (value, newest/highest first?).
_FACT_SORTS = {'release': (release_of, True), 'score': (score_of, True),
               'length': (story_of, False)}


def _alphabetic(g: dict) -> tuple:
    """By name, under the letter it is listed at: "Ōkami" with the O's, and
    whatever starts with no letter first."""
    name = _name(g)
    plain = ''.join(c for c in unicodedata.normalize('NFKD', name) if not unicodedata.combining(c))
    return letter_of(name), plain, name


def sort_games(games, sort: str, facts=None) -> list[dict]:
    """The Library's sorts (a new list): by name, then recently played,
    most played, recently added, size on disk, or from the facts index
    (`facts`: slug -> record) release date, critic score or story length,
    where a game with no value goes last; anything else is by name."""
    out = sorted(games, key=_alphabetic)
    if sort in _FACT_SORTS:
        value, newest = _FACT_SORTS[sort]
        vals = {id(g): value((facts or {}).get(g.get('slug')) or {}) for g in out}
        known = [g for g in out if vals[id(g)] is not None]
        known.sort(key=lambda g: vals[id(g)], reverse=newest)
        return known + [g for g in out if vals[id(g)] is None]
    # Played, but nobody knows when, comes before never played.
    key = {'played': lambda g: (g.get('last_played') or '', bool(g.get('playtime_minutes'))),
           'most': lambda g: g.get('playtime_minutes') or 0,
           'added': lambda g: g.get('added_at') or '',
           'size': lambda g: g.get('disk_bytes') or 0}.get(sort)
    if key is not None:
        out.sort(key=key, reverse=True)
    return out
