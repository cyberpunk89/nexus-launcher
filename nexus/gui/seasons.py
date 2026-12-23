"""Seasons: the GUI side of theme events (w-176, generic since w-197).

The events themselves (dates, files, the saved block) are nexus/events.py;
this module adds what needs the looks: whether to offer an event now, what
"Try it" keeps, and when the user's own look comes back. No Qt and no clock:
every function takes `today`, and `seasons=` swaps the catalogue (tests).

The rules take library.json's `events` block (LibraryPrefs.events). They also
still take the old Festive-only `season` block (LibraryPrefs.season, a view
of `events`) and then answer in that shape:
    offered  the window id (the year it starts in) the offer was shown for
    restore  the user's own look (the PRESET_KEYS part of the appearance)
    applied  the Look "Try it" applied; the restore only runs while the look
             still equals it
Only one event look is borrowed at a time: no offer while a restore waits,
except from an event of higher priority (w-238): its "Try it" keeps the
borrow under it as `then`, which comes back (and is the borrow again) when
the higher one ends.
"""

from datetime import date

from nexus import events
from nexus.events import Event, end_text, status, window_id
from nexus.platform import profile

from .theme import normalize_appearance, PRESET_KEYS

Season = Event
SEASONS = events.bundled()


def current(today: date, seasons=SEASONS) -> Event | None:
    """The event `today` falls in (both ends included) with the highest
    priority, the first in the catalogue among equals; or None."""
    return next((s for s in events.by_priority(seasons) if status(s, today) == 'now'), None)


def season_key(s: Event, today: date) -> int:
    """The year the window started in: 2026 for 1 Dec 2026 to 6 Jan 2027."""
    return window_id(s, today)


def clean_season(raw) -> dict:
    """The old `season` block: junk and old files give the empty block."""
    raw = raw if isinstance(raw, dict) else {}
    offered = raw.get('offered')
    out = {'offered': offered if isinstance(offered, int) and not isinstance(offered, bool)
           else None, 'restore': None, 'applied': None}
    restore, applied = clean_look(raw.get('restore')), clean_look(raw.get('applied'))
    if restore and applied:                  # one without the other can't be restored
        out['restore'], out['applied'] = restore, applied
    return out


def clean_look(raw) -> dict | None:
    """A saved look with valid values, or None for junk."""
    if not isinstance(raw, dict) or not raw:
        return None
    return look_part(normalize_appearance(raw))


def look_part(appearance: dict) -> dict:
    """The part of an appearance a Look sets (not Size or the art tint)."""
    return {k: appearance[k] for k in PRESET_KEYS}


def season_look(s: Event) -> dict:
    """The event's first Look, the one "Try it" applies."""
    return look_part(normalize_appearance(s.looks[0]))


def worn(appearance: dict, block: dict, seasons=SEASONS) -> tuple[Event, dict] | None:
    """(the event, its knobs) while one of the event's Looks is worn, whatever
    the date; None for the user's own look. Knobs: the event's, then that
    Look's, then the user's own values saved for it (events.resolve_knobs)."""
    block = _in(block)[0]
    mine = _identity(normalize_appearance(appearance))
    for s in seasons:
        for lk in s.looks:
            if mine == _identity(normalize_appearance(lk)):
                return s, events.resolve_knobs(s, _entry(block, s)['knobs'], lk['key'])
    return None


def knobs_for(s: Event, appearance: dict, saved) -> dict:
    """The event's knobs as they are (its Look worn) or would be (its first
    Look), with the user's `saved` values: what Settings shows."""
    mine = _identity(normalize_appearance(appearance))
    look = next((lk['key'] for lk in s.looks
                 if mine == _identity(normalize_appearance(lk))), None)
    return events.resolve_knobs(s, saved, look)


WORN_KEYS = ('theme', 'accent', 'partner', 'corners')


def _identity(appearance: dict) -> dict:
    """What makes a Look that Look for worn(): snow and glow may be changed
    while it is worn (look_part stays whole for restore and offers)."""
    return {k: appearance[k] for k in WORN_KEYS}


def _in(block: dict) -> tuple[dict, bool]:
    """(the `events` block, whether `block` was the old `season` shape)."""
    if 'by_key' in block:
        return block, False
    return events.with_legacy(events.clean_events(None), clean_season(block)), True


def _out(block: dict, legacy: bool) -> dict:
    return events.legacy_view(block) if legacy else block


def _entry(block: dict, s: Event) -> dict:
    return block['by_key'].get(s.key) or {'offered': None, 'tried': False, 'knobs': {}}


def should_offer(block: dict, appearance: dict, today: date, seasons=SEASONS) -> Event | None:
    """The event to offer now: the offers are on, it is on now, it wasn't
    offered this window and the look isn't already its Look; the highest
    priority first. While a look is borrowed only an event of higher
    priority than the borrowed one is offered, and only over a single
    borrow (one level of `then`). Inside a higher priority event's window
    nothing of lower priority is offered, declined or not. (First-run setup, Theatre and tests are
    the caller's.)"""
    block, _legacy = _in(block)
    b = block['borrowed']
    if not block['offer'] or (b and b.get('then')):
        return None
    over = None
    if b:
        under = _event(b['key'], seasons)
        over = under.priority if under is not None else 0
    mine = look_part(normalize_appearance(appearance))
    top = None                                   # the highest priority on now
    for s in events.by_priority(seasons):
        if over is not None and s.priority <= over:
            break
        if status(s, today) != 'now':
            continue
        if top is not None and s.priority < top:
            break                                # inside a higher event's window: no lower offer
        top = s.priority
        if _entry(block, s)['offered'] != window_id(s, today) and mine != season_look(s):
            return s
    return None


def _fill(text: str, s: Event) -> str:
    return text.format(name=s.name, end=end_text(s), game=s.game or s.name)


def offer_text(s: Event) -> str:
    return _fill(s.offer, s)


def restored_text(s: Event) -> str:
    return _fill(s.restored, s)


def decline_text(s: Event) -> str:
    return "Not this year" if s.recurring else "Not this time"


def mark_offered(block: dict, s: Event, today: date) -> dict:
    """The block once the offer is shown: asked once a window, whatever the answer."""
    block, legacy = _in(block)
    entry = {**_entry(block, s), 'offered': window_id(s, today)}
    return _out({**block, 'by_key': {**block['by_key'], s.key: entry}}, legacy)


def after_try(block: dict, appearance: dict, s: Event, today: date) -> dict:
    """The block once "Try it" is clicked: the user's look kept, the Look
    noted. Over another event's borrow (a higher priority one, w-238) that
    borrow is kept under it as `then`. One level only, and the user's own
    look always stays the innermost restore: trying the event kept under
    (`then`) wears it again over the own look; trying a third event keeps
    the deepest borrow and drops the middle one; trying the worn event again
    keeps what it had."""
    block, legacy = _in(mark_offered(block, s, today))
    entry = {**_entry(block, s), 'tried': True}
    new = {'key': s.key, 'window': window_id(s, today),
           'restore': look_part(normalize_appearance(appearance)), 'applied': season_look(s)}
    old = block['borrowed']
    deep = old.get('then') if old else None
    if old and old['key'] == s.key:
        new = {**new, 'restore': old['restore']}
        if deep:
            new['then'] = deep
    elif deep and deep['key'] == s.key:
        new['restore'] = deep['restore']
    elif deep:
        new = {**new, 'restore': deep['applied'], 'then': deep}
    elif old:
        new['then'] = {k: old[k] for k in ('key', 'window', 'restore', 'applied')}
    return _out({**block, 'by_key': {**block['by_key'], s.key: entry}, 'borrowed': new}, legacy)


def _event(key, seasons) -> Event | None:
    return next((s for s in seasons if s.key == key), None)


def restore_due(block: dict, today: date, seasons=SEASONS) -> bool:
    """A look is borrowed and its window is over: the event isn't on now, or
    is on in a later window, or is gone from the catalogue."""
    b = _in(block)[0]['borrowed']
    if not b:
        return False
    s = _event(b['key'], seasons)
    return s is None or status(s, today) != 'now' or window_id(s, today) != b['window']


def settle(block: dict, appearance: dict, today: date,
           seasons=SEASONS) -> tuple[dict, dict | None, bool]:
    """(the new block, the appearance to start with or None, whether the look
    came back). Restores only while the look still equals what Try it applied;
    a look the user changed since stays, and the saved restore is dropped.
    With "Restore my own look" off the restore is dropped and the look stays.
    A borrow kept under it (`then`, w-238) becomes the borrow again with its
    look; when that one is over too, its own restore runs as well."""
    return _settle(block, appearance, today, seasons)[:3]


def _settle(block, appearance, today, seasons):
    """settle() plus the key of the last borrow that was restored."""
    events_block, legacy = _in(block)
    b = events_block['borrowed']
    if b and not events_block['restore']:
        return _out({**events_block, 'borrowed': None}, legacy), None, False, None
    if not restore_due(events_block, today, seasons):
        return block, None, False, None
    then = b.get('then')
    ap = normalize_appearance(appearance)
    # Still wearing it the way worn() sees it: Glow and Snow may have changed
    # (turning Glow off calms an event), which must not cancel the restore.
    if _identity(ap) != _identity(normalize_appearance(b['applied'])):
        return _out({**events_block, 'borrowed': None}, legacy), None, False, None
    ap = {**ap, **b['restore']}
    out = _out({**events_block, 'borrowed': then}, legacy)
    if then:
        deeper = _settle(out, ap, today, seasons)
        if deeper[2]:
            return deeper
        if deeper[0] != out:                     # dropped (restore off): the look stays
            return deeper[0], ap, True, b['key']
    return out, ap, True, b['key']


def settle_prefs(prefs, today: date, seasons=SEASONS) -> str | None:
    """Start-up (app.py), before the first stylesheet: bring the user's own
    look back into `prefs.appearance` when the event is over, and save. The
    text to say so (the event's own), or None. Nothing is written otherwise.
    Takes `prefs.events`, or an old-style `prefs.season`."""
    attr = 'events' if hasattr(prefs, 'events') else 'season'
    block = getattr(prefs, attr)
    new, ap, back, key = _settle(block, prefs.appearance, today, seasons)
    if new != block:
        setattr(prefs, attr, new)
        if ap is not None:
            prefs.appearance = normalize_appearance(ap)
        prefs.save()
    if not back:
        return None
    under = _in(new)[0]['borrowed']
    if under:                                    # w-238: the borrow it kept is worn again
        u = _event(under['key'], seasons)
        return f"The {u.name if u else 'event'} look is back."
    s = _event(key, seasons)
    return restored_text(s) if s else "Your own look is back."


# --- Settings › Special events (w-226) ---------------------------------------

_MON = tuple(m[:3] for m in events.MONTHS)


def _day(d: date, year: bool = False) -> str:
    return f"{d.day} {_MON[d.month - 1]}" + (f" {d.year}" if year else "")


def _span(s: Event, today: date) -> tuple[date, date]:
    """(first, last day) of the window `today` is in, or of the next one."""
    if not s.recurring:
        return s.start, s.end
    wid = window_id(s, today)
    first = events._on(wid, s.start)
    return first, events.window_end(s, today)


def dates_text(s: Event, today: date | None = None) -> str:
    """"1 Dec to 6 Jan" (every year) or "10 Feb to 24 Feb 2027" (fixed)."""
    first, last = _span(s, today or profile.today())
    return f"{_day(first)} to {_day(last, not s.recurring)}"


def event_sections(evs, block: dict, today: date) -> dict:
    """The cards of Settings › Special events: {'now', 'coming', 'past'} to
    lists of (event, line, can_open). A coming event is a teaser (its name
    and date, nothing opens); a past one offers "Use this look"."""
    out = {'now': [], 'coming': [], 'past': []}
    for s in evs:
        st = status(s, today)
        first, last = _span(s, today)
        if st == 'now':
            line = f"Until {end_text(s)}"
        elif st == 'coming':
            line = f"Opens {_day(first, not s.recurring)}"
        else:
            line = f"Ran {dates_text(s, today)}"
        out[st].append((s, line, st != 'coming'))
    out['coming'].sort(key=lambda t: _span(t[0], today)[0])
    return out


def can_go_back(block: dict, key: str | None = None) -> bool:
    b = _in(block)[0]['borrowed']
    return bool(b) and (key is None or b['key'] == key)


def back_to_mine(block: dict, appearance: dict) -> tuple[dict, dict | None]:
    """(the new block, the appearance to go back to). The borrowed look is
    dropped; the user's own look comes back whatever they changed since: the
    innermost one when a borrow was kept under it (w-238). With nothing
    borrowed the answer is (block, None)."""
    events_block, legacy = _in(block)
    b = events_block['borrowed']
    if not b:
        return block, None
    ap = {**normalize_appearance(appearance), **(b.get('then') or b)['restore']}
    return _out({**events_block, 'borrowed': None}, legacy), normalize_appearance(ap)
