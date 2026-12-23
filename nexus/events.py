"""Theme events (w-197): limited-time looks, one data file each.

An event is `nexus/data/events/<key>.toml`. This module is the one engine that
reads them: parsing and validation, the dates (every year or a fixed range),
the per-event knobs, and the saved `events` block of library.json. It is pure:
no Qt and no clock (every function takes `today`), so the CLI can use it too,
and it never imports nexus.gui. The GUI side (seasons.py, theme.py) adapts it.

A file that can't be read or doesn't validate is skipped with a log line;
Nexus starts without it.

IP rule (the repo is public): an event ships original art and palettes only.
No game logos, key art, character names or anything traced from them. A
game's title may appear as plain text where it refers to the game (`game`,
the offer text), set in Nexus's own type and never styled like its logotype.

File format (see festive.toml):
    key, name          the id ([a-z0-9-]) and what the UI calls it
    start, end         "MM-DD" strings: every year, may wrap over the new
                       year (never past); or TOML dates: a fixed range
    game               optional, the game's title as plain text
    appid, release     optional: the game's app id (int) and release day (TOML date)
    offer, restored    optional toast texts; {name}, {end} and {game} fill in
    priority           optional 0-9 (default 0): inside its window an event
                       beats one of lower priority (a release event over a
                       yearly one, w-238); bad values are 0 with a log line
    free               optional true for a free-to-play game: the Home widget
                       offers Wishlist / Install / Play, never a price
    font               optional bundled display face (assets/fonts/<font>.ttf,
                       a [a-z0-9-] name); missing or bad: Oswald stands in
    [[themes]]         palettes it adds (key, name, base, surface, overlay,
                       overlay_hi, text, subtle, muted; kind = "light";
                       status = "dawn" | "latte" for a light theme's status colours)
    [[looks]]          Looks it adds (key, name, theme, accent, partner, glow,
                       corners, snow); the first is the one "Try it" applies
    [looks.knobs]      optional, under a [[looks]]: this Look's own value for a
                       knob [knobs] lists too (another logo on the light Look);
                       the user's own choice still wins, on every Look
    [knobs]            the event's own value for each knob in KNOBS it supports
    [[stops]]          optional: the places a tour calls at (place, year), in
                       order. They share the window's days evenly (stop_on);
                       shown while the `tour` knob is on
    [jp]               optional Japanese strings for the jp_accents knob (plain
                       text, drawn small in FONTS.jp while the event is worn and
                       the knob is on): `kicker` above the Home widget's heading,
                       `resume` beside the "Jump back in" / Continue headings.
                       Anything else in the table is ignored with a log line.
"""

import functools
import logging
import re
import tomllib
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

log = logging.getLogger(__name__)

BUNDLED = Path(__file__).resolve().parent / 'data' / 'events'

MONTHS = ("January", "February", "March", "April", "May", "June", "July",
          "August", "September", "October", "November", "December")

OFFER_TEXT = "Try the {name} look until {end}? Your own look comes back after."
RESTORED_TEXT = "Your own look is back. The {name} look stays in Settings → Looks."

# Knob: (default, the values it takes). An event lists the knobs it supports
# with its own value; the user's value wins, and only for a knob the event has.
KNOBS = {
    'background':   ('none', ('none', 'snow', 'grain', 'dots', 'tint', 'stone')),
    'background_strength': ('subtle', ('off', 'subtle', 'full')),
    'cover_screen': ('off', ('off', 'subtle', 'crack')),
    'home_widget':  ('none', ('none', 'advent', 'countdown')),
    'widget_art':   ('sleeve', ('sleeve', 'plaque', 'crown', 'player')),   # the countdown's art
    'theatre_bg':   ('none', ('none', 'record', 'nave')),
    'theatre_intro': (False, (False, True)),     # theatre.webm, once each time Nexus runs
    'play_ticket':  (False, (False, True)),
    'play_style':   ('plain', ('plain', 'drip')),         # Play's own look (w-238)
    'jp_accents':   (False, (False, True)),
    'logo':         ('default', ('default', 'vertical', 'seal', 'drip')),
    'era_shelf':    (False, (False, True)),      # the Library's games by decade
    'tour':         (False, (False, True)),      # [[stops]]: tonight's place
    'sounds':       (False, (False, True)),      # music with the intro films (<film>.opus)
    'confetti':     (False, (False, True)),
}

KEY_RE = re.compile(r'[a-z0-9][a-z0-9-]{0,31}')
_HEX = re.compile(r'#[0-9a-fA-F]{6}')
_MD = re.compile(r'(\d\d)-(\d\d)')
PALETTE = ('base', 'surface', 'overlay', 'overlay_hi', 'text', 'subtle', 'muted')
LOOK_FIELDS = ('theme', 'accent', 'partner', 'glow', 'corners')
MAX_STOPS = 12
STATUS_SETS = ('dark', 'dawn', 'latte')
JP_KEYS = ('kicker', 'resume')
LEGACY_KEY = 'festive'            # the event the old `season` block belongs to


@dataclass(frozen=True)
class Event:
    key: str
    name: str
    start: object             # (month, day) every year, or a date (fixed range)
    end: object               # the last day, same kind as start
    looks: tuple = ()         # dicts: key, name, theme, accent, partner, glow, corners, snow, knobs
    themes: tuple = ()        # dicts: key, name, the PALETTE colours, kind, status
    knobs: dict = field(default_factory=dict)
    game: str | None = None
    offer: str = OFFER_TEXT
    restored: str = RESTORED_TEXT
    appid: int | None = None          # the game's Steam app id (price lookup)
    release: date | None = None       # the game's release day (countdown, sleeve)
    jp: dict = field(default_factory=dict)    # JP_KEYS -> short Japanese text (jp_accents)
    priority: int = 0                 # higher wins inside its window (w-238)
    free: bool = False                # free-to-play: no price, Wishlist / Install / Play
    stops: tuple = ()                 # dicts: place, year (the `tour` knob)
    font: str | None = None           # bundled display face name (assets/fonts/<font>.ttf)

    @property
    def recurring(self) -> bool:
        return isinstance(self.start, tuple)

    @property
    def wraps(self) -> bool:
        return self.recurring and self.end < self.start

    @property
    def look(self) -> str:
        """The Look "Try it" applies: the file's first."""
        return self.looks[0]['key']


# --- Loading -----------------------------------------------------------------

def catalogue(folder=None) -> tuple:
    """Every valid event in `folder` (the bundled one by default), by file
    name. Bad files and a second file with a key already taken are skipped
    with a log line."""
    folder = Path(folder) if folder is not None else BUNDLED
    out, seen = [], set()
    try:
        files = sorted(p for p in folder.iterdir() if p.suffix == '.toml')
    except OSError:
        files = []
    for path in files:
        try:
            with open(path, 'rb') as f:             # binary: no cp1252 on Windows
                ev = _parse(tomllib.load(f), path.name)
        except (OSError, tomllib.TOMLDecodeError, ValueError, TypeError) as e:
            log.warning("event file %s skipped: %s", path.name, e)
            continue
        if ev.key in seen:
            log.warning("event file %s skipped: the key %r is taken", path.name, ev.key)
            continue
        seen.add(ev.key)
        out.append(ev)
    return tuple(out)


@functools.cache
def bundled() -> tuple:
    """The events Nexus ships, read once."""
    return catalogue(BUNDLED)


def _parse(raw: dict, fname: str) -> Event:
    key, name = raw.get('key'), raw.get('name')
    if not isinstance(key, str) or not KEY_RE.fullmatch(key):
        raise ValueError("no valid key")
    if not isinstance(name, str) or not name.strip():
        raise ValueError("no name")
    start, end = _dates(raw.get('start'), raw.get('end'))
    looks = tuple(_look(lk, fname) for lk in _tables(raw, 'looks'))
    if not looks:
        raise ValueError("no [[looks]]")
    themes = tuple(_theme(t) for t in _tables(raw, 'themes'))
    knobs = _knobs(raw.get('knobs'), fname)
    for lk in looks:
        for k in [k for k in lk['knobs'] if k not in knobs]:
            log.warning("event file %s: look %s sets the knob %s, which [knobs] doesn't list",
                        fname, lk['key'], k)
            del lk['knobs'][k]
    texts = {}
    for k, default in (('offer', OFFER_TEXT), ('restored', RESTORED_TEXT)):
        v = raw.get(k, default)
        if not isinstance(v, str):
            raise ValueError(f"{k} is not text")
        try:
            v.format(name='', end='', game='')
        except (KeyError, IndexError, AttributeError, ValueError) as e:
            raise ValueError(f"{k} has a bad {{field}}: {e!r}") from None
        texts[k] = v
    return Event(key, name.strip(), start, end, looks, themes,
                 knobs, _game(raw.get('game'), fname), **texts,
                 appid=_appid(raw.get('appid'), fname),
                 release=_release(raw.get('release'), fname),
                 jp=_jp(raw.get('jp'), fname),
                 priority=_priority(raw.get('priority'), fname),
                 free=_free(raw.get('free'), fname),
                 stops=_stops(raw.get('stops'), fname),
                 font=_font(raw.get('font'), fname))


def _priority(raw, fname) -> int:
    if raw is None:
        return 0
    if type(raw) is int and 0 <= raw <= 9:
        return raw
    log.warning("event file %s: priority must be a whole number 0-9, ignored", fname)
    return 0


def _free(raw, fname) -> bool:
    if raw is None:
        return False
    if type(raw) is bool:
        return raw
    log.warning("event file %s: free must be true or false, ignored", fname)
    return False


def _font(raw, fname) -> str | None:
    if raw is None:
        return None
    if isinstance(raw, str) and KEY_RE.fullmatch(raw):
        return raw
    log.warning("event file %s: font must be a bundled face name, ignored", fname)
    return None


def by_priority(evs) -> tuple:
    """`evs` with the highest priority first; equal ones keep their order."""
    return tuple(sorted(evs, key=lambda e: -e.priority))


def _dates(start, end) -> tuple:
    if isinstance(start, str) and isinstance(end, str):
        return _md(start), _md(end)
    if type(start) is date and type(end) is date:
        if end < start:
            raise ValueError("end is before start")
        return start, end
    raise ValueError('start and end must both be "MM-DD" or both dates')


def _md(text: str) -> tuple:
    m = _MD.fullmatch(text)
    if not m:
        raise ValueError(f"bad date {text!r}")
    md = int(m.group(1)), int(m.group(2))
    date(2000, *md)                                 # ValueError for 02-30; 02-29 is fine
    return md


def _tables(raw, k) -> list:
    v = raw.get(k, [])
    if not isinstance(v, list) or not all(isinstance(t, dict) for t in v):
        raise ValueError(f"{k} must be [[{k}]] tables")
    return v


def _named(t: dict, what: str) -> dict:
    key, name = t.get('key'), t.get('name')
    if not isinstance(key, str) or not KEY_RE.fullmatch(key) \
            or not isinstance(name, str) or not name.strip():
        raise ValueError(f"a {what} needs a key and a name")
    return {'key': key, 'name': name.strip()}


def _look(t: dict, fname: str) -> dict:
    out = _named(t, 'look')
    for k in LOOK_FIELDS:
        if not isinstance(t.get(k), str):
            raise ValueError(f"look {out['key']}: {k} missing")
        out[k] = t[k]
    if not isinstance(t.get('snow', False), bool):
        raise ValueError(f"look {out['key']}: snow is true or false")
    out['snow'] = t.get('snow', False)
    out['knobs'] = _knobs(t.get('knobs'), fname)
    return out


def _theme(t: dict) -> dict:
    out = _named(t, 'theme')
    for k in PALETTE:
        if not isinstance(t.get(k), str) or not _HEX.fullmatch(t[k]):
            raise ValueError(f"theme {out['key']}: {k} is not #rrggbb")
        out[k] = t[k]
    kind, status = t.get('kind', 'dark'), t.get('status', 'dark')
    if kind not in ('dark', 'light') or status not in STATUS_SETS:
        raise ValueError(f"theme {out['key']}: bad kind or status")
    out['kind'], out['status'] = kind, status
    return out


def _valid_knob(k, v) -> bool:
    spec = KNOBS.get(k)
    return spec is not None and type(v) is type(spec[0]) and v in spec[1]


def _knobs(raw, fname) -> dict:
    out = {}
    for k, v in (raw.items() if isinstance(raw, dict) else ()):
        if _valid_knob(k, v):
            out[k] = v
        else:
            log.warning("event file %s: knob %s = %r ignored", fname, k, v)
    return out


def _jp(raw, fname) -> dict:
    """The [jp] strings: short single-line plain text under JP_KEYS; anything
    else is ignored with a log line."""
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        log.warning("event file %s: [jp] must be a table, ignored", fname)
        return {}
    out = {}
    for k, v in raw.items():
        text = ' '.join(v.split()) if isinstance(v, str) and v.isprintable() else ''
        if k in JP_KEYS and text and len(text) <= 24 and not any(c in text for c in '<>&'):
            out[k] = text
        else:
            log.warning("event file %s: jp %s = %r ignored", fname, k, v)
    return out


def _plain(raw, limit: int) -> str:
    """`raw` as one line of plain text, '' when it isn't that."""
    text = ' '.join(raw.split()) if isinstance(raw, str) and raw.isprintable() else ''
    return text if len(text) <= limit and not any(c in text for c in '<>&') else ''


def _stops(raw, fname) -> tuple:
    """The [[stops]]: a place (plain text) and a year each; a bad one is left
    out with a log line."""
    out = []
    for t in raw if isinstance(raw, list) else ():
        place = _plain(t.get('place'), 24) if isinstance(t, dict) else ''
        year = t.get('year') if place else None
        if type(year) is int and 1000 <= year <= 9999:
            out.append({'place': place, 'year': year})
        else:
            log.warning("event file %s: stop %r ignored", fname, t)
    return tuple(out[:MAX_STOPS])


def _game(raw, fname) -> str | None:
    if raw is None:
        return None
    text = _plain(raw, 80)
    if not text:
        log.warning("event file %s: game must be a plain title, ignored", fname)
        return None
    return text


def _appid(raw, fname) -> int | None:
    if raw is None:
        return None
    if type(raw) is int and raw > 0:
        return raw
    log.warning("event file %s: appid must be a positive whole number, ignored", fname)
    return None


def _release(raw, fname) -> date | None:
    if raw is None:
        return None
    if type(raw) is date:
        return raw
    log.warning("event file %s: release must be a TOML date, ignored", fname)
    return None


# --- Dates -------------------------------------------------------------------

def _on(year: int, md: tuple) -> date:
    """(month, day) in `year`; 29 February is the 28th in other years."""
    try:
        return date(year, *md)
    except ValueError:
        return date(year, md[0], md[1] - 1)


def status(ev: Event, today: date) -> str:
    """'now' (both ends included), 'coming' or 'past'. An event that comes
    back every year is never past."""
    if not ev.recurring:
        return 'coming' if today < ev.start else 'now' if today <= ev.end else 'past'
    md = (today.month, today.day)
    inside = (md >= ev.start or md <= ev.end) if ev.wraps else ev.start <= md <= ev.end
    return 'now' if inside else 'coming'


def window_id(ev: Event, today: date) -> int:
    """The year the window `today` is in (or the next one) starts in: 2026
    for 1 Dec 2026 to 6 Jan 2027. A fixed range has one window."""
    if not ev.recurring:
        return ev.start.year
    md = (today.month, today.day)
    if ev.wraps:
        return today.year - 1 if md <= ev.end else today.year
    return today.year + 1 if md > ev.end else today.year


def window_end(ev: Event, today: date) -> date:
    """The last day of the window `today` is in, or of the next one."""
    if not ev.recurring:
        return ev.end
    return _on(window_id(ev, today) + (1 if ev.wraps else 0), ev.end)


def end_text(ev: Event) -> str:
    """The last day as the offer says it: "6 January"."""
    month, day = (ev.end.month, ev.end.day) if not ev.recurring else ev.end
    return f"{day} {MONTHS[month - 1]}"


def stop_on(ev: Event, today: date) -> int | None:
    """Which of the event's stops (an index) the tour is at `today`: the
    window's days shared evenly, in order. None outside it or without any."""
    if not ev.stops or status(ev, today) != 'now':
        return None
    first = _on(window_id(ev, today), ev.start) if ev.recurring else ev.start
    days = (window_end(ev, today) - first).days + 1
    return min(len(ev.stops) - 1, (today - first).days * len(ev.stops) // days)


# --- Knobs -------------------------------------------------------------------

NEUTRAL = ('none', 'off', 'default', 'plain', False)   # a knob's "nothing of the event's"
ALL_LEVELS = ('background_strength',)                  # knobs that keep every value


# Switches an event offers even when its file has them off: listing `sounds` at
# all says the event has some, its value only whether they start on.
OFFERED = ('sounds',)


def knob_choices(ev: Event, k: str) -> tuple:
    """The values the user may pick for knob `k` under this event: the
    knob's neutral value and the ones the event's file sets (for the event
    or for one of its Looks), in KNOBS order, never another event's values (w-238). Background strength keeps all its
    levels, and OFFERED both. Empty for a knob the event doesn't list."""
    if k not in ev.knobs or k not in KNOBS:
        return ()
    vals = KNOBS[k][1]
    if k in ALL_LEVELS:
        return tuple(vals)
    mine = [ev.knobs[k]] + [lk['knobs'][k] for lk in ev.looks if k in lk.get('knobs', ())]
    return tuple(v for v in vals if v in NEUTRAL or v in mine or k in OFFERED)


def resolve_knobs(ev: Event, user, look: str | None = None) -> dict:
    """Every knob's value: the default, then the event's, then the Look's
    (`look`, its key; the event's first when None), then the user's.
    A user value only counts for a knob the event supports and only when it
    is one of that event's choices (knob_choices)."""
    user = user if isinstance(user, dict) else {}
    out = {k: spec[0] for k, spec in KNOBS.items()}
    lk = next((x for x in ev.looks if x['key'] == look), ev.looks[0] if ev.looks else {})
    for k, v in {**ev.knobs, **lk.get('knobs', {})}.items():
        out[k] = v
        u = user.get(k)
        if _valid_knob(k, u) and any(u is c or (type(u) is type(c) and u == c)
                                     for c in knob_choices(ev, k)):
            out[k] = u
    return out


# --- The saved block -----------------------------------------------------------
# library.json `events`:
#   offer     "Offer me new events": False means no offer toast
#   restore   "Restore my own look": False drops `borrowed`, the look stays
#   placed    event keys whose Home card was put on Home once (w-238; absent
#             when none): never again, so a card the user removed stays gone
#   borrowed  the one event look being worn: {key, window, restore (the
#             user's own look), applied (the event's)}; the restore only runs
#             while the look still equals `applied`
#   by_key    per event: offered (the window id it was offered for), tried,
#             knobs (the user's own knob values)
# An older Nexus keeps a `season` block for Festive alone; it migrates here
# and is still written next to it (LibraryPrefs.season is its view).

def _year(v) -> int | None:
    return v if isinstance(v, int) and not isinstance(v, bool) else None


def _keep_look(raw) -> dict | None:
    return dict(raw) if isinstance(raw, dict) and raw else None


def clean_events(raw, legacy_season=None, look=_keep_look) -> dict:
    """The `events` block with only valid values; junk gives the empty one.
    `legacy_season` is the old `season` block: the source when there is no
    `events` yet, and a later offer in it (an older Nexus ran) still counts.
    `look` cleans a saved look (the GUI passes one that knows the themes)."""
    raw = raw if isinstance(raw, dict) else {}
    # Offer and restore are always on (2026-12-08): an event is rare, so it is
    # offered, and a borrowed look always goes back. Old saved False values are ignored.
    out = {'offer': True, 'restore': True,
           'borrowed': None, 'by_key': {}}
    by_key = raw.get('by_key') if isinstance(raw.get('by_key'), dict) else {}
    for k, v in by_key.items():
        if isinstance(k, str) and KEY_RE.fullmatch(k) and isinstance(v, dict):
            out['by_key'][k] = {'offered': _year(v.get('offered')), 'tried': v.get('tried') is True,
                                'knobs': dict(v['knobs']) if isinstance(v.get('knobs'), dict)
                                else {}}
    placed = raw.get('placed') if isinstance(raw.get('placed'), list) else []
    placed = sorted({k for k in placed if isinstance(k, str) and KEY_RE.fullmatch(k)})
    if placed:                        # events whose Home card was put on Home once (w-238)
        out['placed'] = placed
    out['borrowed'] = _borrow(raw.get('borrowed'), look)
    if out['borrowed'] is not None:
        then = _borrow(raw['borrowed'].get('then'), look)
        if then is not None and then['key'] != out['borrowed']['key']:
            out['borrowed']['then'] = then        # the borrow under it (w-238), one level
    season = legacy_season if isinstance(legacy_season, dict) else {}
    restore, applied = look(season.get('restore')), look(season.get('applied'))
    cleaned = {'offered': _year(season.get('offered')),
               'restore': restore if restore and applied else None,
               'applied': applied if restore and applied else None}
    if 'by_key' not in raw and 'borrowed' not in raw:     # no `events` yet: migrate
        return with_legacy(out, cleaned)
    if not isinstance(legacy_season, dict):
        return out
    # This version writes `season` to match `events`, so a difference means an
    # older Nexus ran since (a downgrade): its Try it or its restore counts. An
    # earlier offer can't come from there, so the later one is kept.
    mine = _entry(out, LEGACY_KEY)['offered']
    if mine is not None and (cleaned['offered'] is None or cleaned['offered'] < mine):
        cleaned['offered'] = mine
    return out if cleaned == legacy_view(out) else with_legacy(out, cleaned)


def _borrow(b, look) -> dict | None:
    """A borrowed look with valid values, or None. `then` is the caller's."""
    if isinstance(b, dict) and isinstance(b.get('key'), str) and KEY_RE.fullmatch(b['key']) \
            and _year(b.get('window')) is not None:
        restore, applied = look(b.get('restore')), look(b.get('applied'))
        if restore and applied:                 # one without the other can't be restored
            return {'key': b['key'], 'window': b['window'], 'restore': restore, 'applied': applied}
    return None


def _entry(block: dict, key: str) -> dict:
    return block['by_key'].get(key) or {'offered': None, 'tried': False, 'knobs': {}}


def legacy_view(block: dict) -> dict:
    """The old `season` block (Festive alone) read from `events`."""
    b = block.get('borrowed') or {}
    mine = b.get('key') == LEGACY_KEY
    return {'offered': _entry(block, LEGACY_KEY)['offered'],
            'restore': b['restore'] if mine else None,
            'applied': b['applied'] if mine else None}


def with_legacy(block: dict, season: dict) -> dict:
    """`block` with an old-style `season` block written into it: Festive's
    offer, and its borrowed look (a borrowed look of another event stays)."""
    by_key = dict(block['by_key'])
    entry = _entry(block, LEGACY_KEY)
    offered, restore, applied = season.get('offered'), season.get('restore'), season.get('applied')
    borrowed = block.get('borrowed')
    if restore and applied:
        borrowed = {'key': LEGACY_KEY, 'window': offered, 'restore': restore, 'applied': applied}
        entry = {**entry, 'tried': True}
    elif borrowed and borrowed['key'] == LEGACY_KEY:
        borrowed = None
    entry = {**entry, 'offered': offered}
    if entry != {'offered': None, 'tried': False, 'knobs': {}} or LEGACY_KEY in by_key:
        by_key[LEGACY_KEY] = entry
    return {**block, 'borrowed': borrowed, 'by_key': by_key}
