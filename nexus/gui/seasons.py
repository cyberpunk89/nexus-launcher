"""Seasons: a date table, and the pure rules for the festive offer (w-176).

No Qt and no clock: every function takes `today`, so a test (or a widget) never
depends on the real date. The window shows the offer and applies a Look; this
module only decides.

`library.json` keeps a `season` block (LibraryPrefs.season):
    offered  the season key (the year it starts in) the offer was shown for
    restore  the user's own look (the PRESET_KEYS part of the appearance)
    applied  the Look "Try it" applied; the restore only runs while the look
             still equals it
"""

from dataclasses import dataclass
from datetime import date

from .theme import normalize_appearance, PRESET_KEYS, PRESETS

MONTHS = ("January", "February", "March", "April", "May", "June", "July",
          "August", "September", "October", "November", "December")


@dataclass(frozen=True)
class Season:
    key: str
    name: str                 # what the UI calls it ("Festive")
    start: tuple              # (month, day), the first day
    end: tuple                # (month, day), the last day; before start = over the new year
    look: str                 # the PRESETS key the offer applies

    @property
    def wraps(self) -> bool:
        return self.end < self.start


SEASONS = (Season('festive', "Festive", (12, 1), (1, 6), 'festive'),)


def current(today: date, seasons=SEASONS) -> Season | None:
    """The season `today` falls in (both ends included), or None."""
    md = (today.month, today.day)
    for s in seasons:
        if (md >= s.start or md <= s.end) if s.wraps else s.start <= md <= s.end:
            return s
    return None


def season_key(s: Season, today: date) -> int:
    """The year the season started in: 2026 for 1 Dec 2026 to 6 Jan 2027."""
    return today.year - 1 if s.wraps and (today.month, today.day) <= s.end else today.year


def clean_season(raw) -> dict:
    """The saved `season` block: junk and old files give the empty block."""
    raw = raw if isinstance(raw, dict) else {}
    offered = raw.get('offered')
    out = {'offered': offered if isinstance(offered, int) and not isinstance(offered, bool)
           else None, 'restore': None, 'applied': None}
    restore, applied = _look(raw.get('restore')), _look(raw.get('applied'))
    if restore and applied:                  # one without the other can't be restored
        out['restore'], out['applied'] = restore, applied
    return out


def _look(raw) -> dict | None:
    if not isinstance(raw, dict) or not raw:
        return None
    return look_part(normalize_appearance(raw))


def look_part(appearance: dict) -> dict:
    """The part of an appearance a Look sets (not Size or the art tint)."""
    return {k: appearance[k] for k in PRESET_KEYS}


def season_look(s: Season) -> dict:
    return look_part(normalize_appearance(PRESETS[s.look][1]))


def should_offer(block: dict, appearance: dict, today: date) -> Season | None:
    """The season to offer now: in one, not offered this year, and the look
    isn't already its Look. (First-run setup and tests are the caller's.)"""
    s = current(today)
    if s is None or block.get('offered') == season_key(s, today):
        return None
    if look_part(normalize_appearance(appearance)) == season_look(s):
        return None
    return s


def offer_text(s: Season) -> str:
    month, day = s.end
    return (f"Try the {s.name} look until {day} {MONTHS[month - 1]}? "
            f"Your own look comes back after.")


def after_try(block: dict, appearance: dict, s: Season, today: date) -> dict:
    """The block once "Try it" is clicked: the user's look kept, the Look noted."""
    return {'offered': season_key(s, today), 'restore': look_part(normalize_appearance(appearance)),
            'applied': season_look(s)}


def restore_due(block: dict, today: date) -> bool:
    """A restore is waiting and its season is over: today is outside every
    season, or in a later year's."""
    if not block.get('restore'):
        return False
    s = current(today)
    return s is None or season_key(s, today) != block.get('offered')


def settle(block: dict, appearance: dict, today: date) -> tuple[dict, dict | None, bool]:
    """(the new block, the appearance to start with or None, whether the look
    came back). Restores only while the look still equals what Try it applied;
    a look the user changed since stays, and the saved restore is dropped."""
    if not restore_due(block, today):
        return block, None, False
    out = {**block, 'restore': None, 'applied': None}
    ap = normalize_appearance(appearance)
    if look_part(ap) != block['applied']:
        return out, None, False
    return out, {**ap, **block['restore']}, True


RESTORED_TEXT = "Your own look is back. The Festive look stays in Settings \u2192 Looks."


def settle_prefs(prefs, today: date) -> bool:
    """Start-up (app.py), before the first stylesheet: bring the user's own
    look back into `prefs.appearance` when the season is over, and save. True
    when it came back (the window says so). Nothing is written otherwise."""
    block, ap, back = settle(prefs.season, prefs.appearance, today)
    if block != prefs.season:
        prefs.season = block
        if ap is not None:
            prefs.appearance = normalize_appearance(ap)
        prefs.save()
    return back
