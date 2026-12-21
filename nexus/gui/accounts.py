"""Settings > Accounts and keys (w-237): what each account says on its card,
its sub-page's header and Theatre's sheet, worked out from what Nexus
already knows (the CLI's last answers and the fields on the page). Pure:
no Qt, nothing asked here. The widgets are in accounts_view.py.

There is never an overall "N of M linked" count: not every account needs
linking. Status lives on each card's chip; the nav dot, the Overview line
and Worth a look speak only for accounts that need the user."""

import time
from dataclasses import dataclass, field
from datetime import datetime


@dataclass(frozen=True)
class Account:
    key: str
    name: str
    shelf: str                  # 'stores' | 'services'
    groups: tuple               # its SettingsSection keys in the accounts category
    tile: str                   # the short word on its tile
    desc: str = ''              # the sub-page's line ('' = its one group's)
    logo: str = ''              # assets/stores/<logo>.svg, else the G[<logo>] glyph; '' = the word


ACCOUNTS = (
    Account('gog', "GOG", 'stores', ('gog',), "GOG", logo='gog'),
    Account('epic', "Epic Games", 'stores', ('epic',), "EPIC", logo='epic'),
    Account('gamedb', "Game-db", 'services', ('gamedb',), "GDB", logo='gamedb'),
    Account('sgdb', "SteamGridDB", 'services', ('sgdb',), "SGDB", logo='grid'),
    Account('steam', "Steam", 'services', ('steam', 'friends'), "STM",
            "The Steam account that gets the shortcuts, and your Steam friends.", logo='steam'),
)
BY_KEY = {a.key: a for a in ACCOUNTS}
SHELVES = (('stores', "Stores", 'library'), ('services', "Services and keys", 'link'))
# Rows under the category's Advanced, by the account they belong to.
ADV_OWNER = {'sessions_other': 'gamedb', 'device': 'gamedb', 'friends_steamid': 'steam'}


def account_of_group(group: str) -> str | None:
    return next((a.key for a in ACCOUNTS if group in a.groups), None)


@dataclass
class AccountStatus:
    state: str                  # 'linked' | 'needs' | 'off' | 'looking'
    chip: str
    line: str
    facts: list = field(default_factory=list)    # (value, label), the sub-page's header
    action: str | None = None   # the card's button, if any
    verb: str = 'go'            # 'sync' | 'refresh' | 'go' (open the sub-page at fix_row)
    fix_row: str | None = None  # the row (short key) that sees to it
    worth: tuple | None = None  # (title, button) for Worth a look, when it needs you

    @property
    def pill(self) -> str:
        """The chip's OvPill state."""
        return {'linked': 'success', 'needs': 'warning', 'off': 'muted'}.get(self.state, '')


CHIPS = {'linked': "Linked", 'needs': "Needs you", 'off': "Not linked",
         'looking': "Looking\u2026", 'unknown': "Can't tell"}
# Friends errors that mean "not set up": the answer still carries the old cache, but
# nothing is shown from it. A refused key, no network or a throttle keep it.
UNSET_ERRORS = ('no-key', 'no-account')


def _chip(state: str) -> str:
    return CHIPS[state]


def _day(ts: float) -> str:
    d = datetime.fromtimestamp(ts)
    return f"{d.day} {d:%b}"


def _when(ts, now: float | None = None) -> str | None:
    """'today 11:26' or '1 Dec 21:40' for a Unix time."""
    try:
        d = datetime.fromtimestamp(float(ts))
    except (TypeError, ValueError, OverflowError, OSError):
        return None
    today = datetime.fromtimestamp(time.time() if now is None else now).date()
    return f"today {d:%H:%M}" if d.date() == today else f"{d.day} {d:%b} {d:%H:%M}"


def _games(n: int) -> str:
    return f"{n} game{'' if n == 1 else 's'}"


def store_status(key: str, label: str, st: dict | None, err: str = '',
                 now: float | None = None) -> AccountStatus:
    """A store account (GOG, Epic) from its --*-status answer."""
    if st is None:
        if err:
            return AccountStatus('off', _chip('unknown'),
                                 f"Couldn't read the {label} sign-in: {err}")
        return AccountStatus('looking', _chip('looking'), "Looking\u2026")
    if not st.get('signed_in'):
        return AccountStatus('off', _chip('off'), f"Not signed in: sign in to list your {label} "
                             "games.", action="Sign in", fix_row=f'{key}_open')
    if st.get('reading'):                       # just signed in: the first read runs
        return AccountStatus('looking', _chip('looking'), f"Signed in. Reading your {label} "
                             "games\u2026", fix_row=f'{key}_account')
    n = st.get('count') or 0
    when = _when(st.get('synced_at'), now) if st.get('synced_at') else None
    facts = [(_games(n), "Listed")]
    if when:
        facts.append((when, "Last read"))
    problem = st.get('error') or {}
    if problem.get('kind') == 'auth':
        at = problem.get('at')
        day = _day(float(at)) if isinstance(at, (int, float)) else None
        if day:
            facts.append((day, "Sign-in ran out"))
        line = (f"The sign-in ran out{f' on {day}' if day else ''}. "
                f"Your {_games(n)} stay{'s' if n == 1 else ''} listed.")
        return AccountStatus('needs', _chip('needs'), line, facts, fix_row=f'{key}_open',
                             worth=(f"{label} needs you", "Sign in again"))
    line = f"{_games(n)} · " + (f"read {when}" if when else "not read yet")
    return AccountStatus('linked', _chip('linked'), line, facts, action="Sync now", verb='sync',
                         fix_row=f'{key}_account')


def gamedb_status(enabled: bool, url: bool, token: bool) -> AccountStatus:
    """Game-db: the Deals page switch, its address and the token (config or env)."""
    if not enabled:
        return AccountStatus('off', _chip('off'), "Off: no Deals page, and game pages ask "
                             "ProtonDB and HowLongToBeat themselves.", action="Set up",
                             fix_row='deals')
    if not url:
        return AccountStatus('needs', _chip('needs'), "Deals is on, but Nexus doesn't know "
                             "your Game-db address.", fix_row='gamedb_url',
                             worth=("Deals is on without a Game-db address", "Add it"))
    if not token:
        return AccountStatus('needs', _chip('needs'), "Wishlist deals need a token from your "
                             "Game-db account.", fix_row='gamedb_token',
                             worth=("Deals is on without a Game-db token", "Add a token"))
    return AccountStatus('linked', _chip('linked'), "Deals page, game details and play sessions.",
                         fix_row='deals')


def sgdb_status(has_key: bool) -> AccountStatus:
    """SteamGridDB: a key or not. Never needs you: Steam's art is fine."""
    if has_key:
        return AccountStatus('linked', _chip('linked'), "Covers, heroes and logos for every "
                             "game.", fix_row='sgdb_key')
    return AccountStatus('off', _chip('off'), "No key: covers and heroes come from Steam only.",
                         action="Add a key", fix_row='sgdb_key')


# A refused friends answer, and the row that fixes it.
STEAM_FIX = {'bad-key': 'steam_web_api_key', 'private-list': 'friends_privacy',
             'no-account': 'steam_account'}


# w-246: GetOwnedGames answers a profile with private game details with nothing.
OWNED_PRIVATE = ("Steam keeps your game list private, so games you haven't installed "
                 "don't show: make Game details public on Steam (Edit Profile \u203a Privacy "
                 "Settings).")


def _owned(data: dict | None) -> dict:
    o = (data or {}).get('owned')
    return o if isinstance(o, dict) else {}


def steam_status(data: dict | None, enabled: bool, have_key: bool, err: str = '',
                 now: float | None = None) -> AccountStatus:
    """Steam: the account for shortcuts and the friends answer (`--friends --json`),
    whose `owned` part says what the key's owned-games list found (w-246)."""
    private = _owned(data).get('status') == 'empty'
    if not have_key:
        return AccountStatus('off', _chip('off'), "Shortcuts go to your Steam. Add a Web API "
                             "key to see your friends.", action="Add a key",
                             fix_row='steam_web_api_key')
    if not enabled:
        return AccountStatus('off', _chip('off'), "Shortcuts go to your Steam. Friends are "
                             "off." + (" " + OWNED_PRIVATE if private else ""),
                             action="Show friends", fix_row='friends')
    if not data:
        if err:                                 # the CLI failed: say so, like a store
            return AccountStatus('off', _chip('unknown'), f"Couldn't ask Steam: {err}",
                                 action="Refresh now", verb='refresh', fix_row='friends_status')
        return AccountStatus('looking', _chip('looking'), "Looking\u2026",
                             fix_row='friends_status')
    error, _note = friends_problem(data)
    if error:
        kind = (data.get('error') or {}).get('kind')
        return AccountStatus('needs', _chip('needs'), error, fix_row=STEAM_FIX.get(kind),
                             worth=("Steam friends need you", "Fix it"))
    who = (data.get('account') or {}).get('persona') or ''
    text = friends_status_text(data, '', now)
    c = data.get('counts') or {}
    facts = [(str(c.get('total') or 0), "Friends")]
    ago = _ago_text(data.get('updated'), now)
    if ago:
        facts.append((ago.replace("updated ", ""), "Updated"))
    if who:
        facts.insert(0, (who, "Signed in as"))
    owned = _owned(data)
    if owned.get('status') == 'games':
        facts.append((str(owned.get('count') or 0), "Games you own"))
    elif private:
        facts.append(("Private", "Games you own"))
        text = f"{text} {OWNED_PRIVATE}"
    return AccountStatus('linked', _chip('linked'), f"{who} · {text}" if who else text,
                         facts, action="Refresh now", verb='refresh', fix_row='friends_status')


def all_statuses(stores, gdb: tuple, sgdb_key: bool, friends: tuple,
                 now: float | None = None) -> dict:
    """Every account's status, in ACCOUNTS order. `stores`: (key, label, answer, err)
    each; `gdb`: (enabled, url, token); `friends`: (answer, enabled, have_key[, err]).
    Settings and Theatre's sheet both read what they know through this."""
    sts = {k: store_status(k, label, data, err, now) for k, label, data, err in stores}
    sts['gamedb'] = gamedb_status(*gdb)
    sts['sgdb'] = sgdb_status(sgdb_key)
    sts['steam'] = steam_status(*friends, now=now)
    return {a.key: sts[a.key] for a in ACCOUNTS if a.key in sts}


def needs(sts: dict) -> list[str]:
    """The accounts that need the user, in ACCOUNTS order."""
    return [a.key for a in ACCOUNTS if a.key in sts and sts[a.key].state == 'needs']


def overview_line(sts: dict) -> str:
    """Overview's Accounts card: who needs you, else what lives there. Never a count of
    what is linked."""
    names = [BY_KEY[k].name for k in needs(sts)]
    if not names:
        return "Stores, services and keys"
    if len(names) == 1:
        return f"{names[0]} needs you"
    if len(names) == 2:
        return f"{names[0]} and {names[1]} need you"
    return f"{len(names)} accounts need you"


def worth_items(sts: dict) -> list[tuple[str, str, str, str, str]]:
    """Worth a look's (title, line, button, category, row): needs-you only."""
    out = []
    for k in needs(sts):
        st = sts[k]
        title, button = st.worth or (f"{BY_KEY[k].name} needs you", "Fix it")
        out.append((title, st.line, button, 'accounts', st.fix_row or k))
    return out


# ---- Steam friends' lines (from settings.py, w-80/w-84) ----
def _ago_text(iso: str | None, now: float | None = None) -> str | None:
    """'updated 3 min ago' for an ISO time from the CLI."""
    if not iso:
        return None
    try:
        ts = datetime.fromisoformat(iso).timestamp()
    except (TypeError, ValueError):
        return None
    mins = int(((time.time() if now is None else now) - ts) // 60)
    if mins < 1:
        return "updated just now"
    if mins < 60:
        return f"updated {mins} min ago"
    if mins < 48 * 60:
        return f"updated {mins // 60} h ago"
    return f"updated {mins // 1440} days ago"


def friends_status_text(data: dict | None, err: str = '', now: float | None = None) -> str:
    """The Settings status line for a `--friends --json` answer:
    '10 friends · 7 public · 3 private · updated 2 min ago'. Its error is
    shown apart (friends_problem)."""
    if not data:
        return f"Couldn't ask: {err or 'no answer'}"
    c = data.get('counts') or {}
    error = data.get('error') or None
    # w-84: with Game-db friends live, the Steam counts leave them out (and
    # are nothing while Steam isn't set up); they get their own part.
    gdb = data['gamedb'].get('count') or 0 if data.get('gamedb') else None
    steam_unset = gdb is not None and (error or {}).get('kind') in UNSET_ERRORS
    total = 0 if steam_unset else (c.get('total') or 0) - (gdb or 0)
    parts = []
    if total:
        parts.append(f"{total} friend{'' if total == 1 else 's'} · "
                     f"{c.get('public', 0) - (gdb or 0)} "
                     f"public · {c.get('private', 0)} private")
    elif data.get('updated') and not error:
        parts.append("No friends on this Steam account")
    if gdb:
        parts.append(f"{gdb} on Game-db")
    elif steam_unset:
        return "Nobody on Game-db shares with you yet"
    # Without Steam its time is a stale cache's: Game-db's says more.
    ago = _ago_text(data['gamedb'].get('updated') if steam_unset else data.get('updated'), now)
    if ago and parts:
        parts.append(ago)
    if parts:
        return " · ".join(parts)
    return "Nothing found yet." if error else "Not asked yet: Refresh now asks Steam."


def friends_problem(data: dict | None) -> tuple[str | None, str | None]:
    """(error, note) for a `--friends` answer: a refused key, no account or a
    private list is an error to fix; too many requests or no network only a
    note (the last good copy is still shown)."""
    e = (data or {}).get('error') or None
    if not e:
        return None, None
    msg = e.get('message') or e.get('kind') or "error"
    return (msg, None) if e.get('kind') in ('bad-key', 'no-account', 'private-list') \
        else (None, msg)
