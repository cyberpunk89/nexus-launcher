"""Facts about a game shown in several places: install/play state, compat."""

import html
from datetime import datetime

from nexus.dupes import is_installed  # noqa: F401  (the duplicate rule's own)

from .fmt import steam_install_text
from .theme import is_light, P


SOURCE_LABEL = {'nexus': 'Repack', 'steam': 'Steam', 'heroic': 'Heroic', 'epic': 'Epic',
                'gog': 'GOG'}
TIER_COLORS = {'platinum': '#b4c7dc', 'gold': '#cfb53b', 'silver': '#a6a6a6',
               'bronze': '#cd7f32', 'borked': '#eb6f92', 'native': '#9ccfd8'}
PCGW_COLORS = {'true': 'success', 'always on': 'success', 'limited': 'warning',
               'hackable': 'warning', 'false': 'danger', 'n/a': 'muted'}
PCGW_WORDS = {'true': 'yes', 'false': 'no', 'hackable': 'with a fix', 'always on': 'always on',
              'limited': 'limited', 'n/a': 'n/a'}


def dlc_names(dlc, cap: int = 3) -> str:
    """'A, B' or 'A, B, C and 2 more': the owned DLC an install left out."""
    names = [str(d.get('name')) for d in dlc_list(dlc)]
    return ', '.join(names[:cap]) + (f" and {len(names) - cap} more" if len(names) > cap else '')


def dlc_list(dlc) -> list:
    """The {'id', 'name'} rows of a game's `store_dlc_left_out` (anything
    else is no DLC)."""
    return [d for d in dlc if isinstance(d, dict) and d.get('name')] if isinstance(dlc, list) else []


def dlc_left_out_line(dlc) -> tuple[str, str]:
    """(the line for the game page, its tooltip of names); ('', '') for none."""
    rows = dlc_list(dlc)
    if not rows:
        return '', ''
    n = len(rows)
    return (f"{n} DLC you own aren't installed yet" if n != 1
            else "1 DLC you own isn't installed yet"), '\n'.join(str(d['name']) for d in rows)


def dlc_summary(game: dict) -> str:
    """"2 of 4 installed" for a store game's DLC, '' when it has none."""
    have = len(dlc_list(game.get('store_dlc')))
    out = len(dlc_list(game.get('store_dlc_left_out')))
    return f"{have} of {have + out} installed" if have + out else ''


def dlc_wanted(game: dict) -> bool:
    """Whether a store game has DLC to manage (the DLC… action, Manage → DLC)."""
    return bool(game.get('store_spec')) and bool(
        game.get('store_dlc') or game.get('store_dlc_left_out') or game.get('store_dlc_failed'))


def anticheat_warning(tips: dict) -> str | None:
    """One line when Are We Anti-Cheat Yet says online play won't work."""
    ac = (tips or {}).get('anticheat') or {}
    if ac.get('status') not in ('Broken', 'Denied'):
        return None
    what = ', '.join(ac.get('anticheats') or []) or 'its anti-cheat'
    verb = "is blocked by the developer" if ac['status'] == 'Denied' else "doesn't run"
    return f"Online play: {what} {verb} on Linux — multiplayer likely won't work."


def compat_facts(tips: dict) -> tuple[list[tuple[str, str | None, bool]], str]:
    """(lines, rich-text detail) for Steam Deck, anti-cheat and
    PCGamingWiki facts. Lines are (text, colour, bold) like the Theatre
    cards; the detail escapes everything and links only https URLs."""
    tips = tips or {}
    lines, more = [], []
    dk = tips.get('deck') or {}
    if dk.get('deck'):
        lines.append((f"Steam Deck {dk['deck']}", {'Verified': P['success'], 'Playable':
                      P['warning'], 'Unsupported': P['danger']}.get(dk['deck']), False))
        more.append(f"<p><b>Steam Deck</b>: {html.escape(dk['deck'])}"
                    + (f" · SteamOS {html.escape(dk['steamos'])}" if dk.get('steamos') else '')
                    + "</p>")
    elif dk.get('steamos'):
        lines.append((f"SteamOS {dk['steamos']}", None, False))
        more.append(f"<p><b>SteamOS</b>: {html.escape(dk['steamos'])}</p>")
    ac = tips.get('anticheat') or {}
    if ac.get('status'):
        bad = ac['status'] in ('Broken', 'Denied')
        lines.append((f"Anti-cheat {ac['status'].lower()}", P['danger'] if bad else None, bad))
        link = (f" <a href='{html.escape(ac['url'])}' style='color:{P['accent']}'>details</a>"
                if str(ac.get('url', '')).startswith('https://') else '')
        more.append(f"<p><b>Anti-cheat</b> ({html.escape(', '.join(ac.get('anticheats') or []))})"
                    f": {html.escape(ac['status'])}"
                    + (f" — {html.escape(ac['note'])}" if ac.get('note') else '') + link + "</p>")
    pw = tips.get('pcgw') or {}
    if pw:
        sup = pw.get('support') or {}
        good = [k for k, v in sup.items() if v in ('true', 'always on')]
        if good:
            lines.append((', '.join(good[:3]), P['subtext'], False))
        chips = " · ".join(f"<span style='color:{P[PCGW_COLORS.get(v, 'muted')]}'>"
                           f"{html.escape(k)}: {html.escape(PCGW_WORDS.get(v, v))}</span>"
                           for k, v in sup.items())
        fixes = pw.get('fixes') or []
        link = (f"<a href='{html.escape(pw['url'])}' style='color:{P['accent']}'>"
                "Open on PCGamingWiki</a>" if str(pw.get('url', '')).startswith('https://')
                else '')
        more.append("<p>" + (chips or "No support table yet") + "</p>"
                    + (f"<p>{html.escape(', '.join(pw.get('apis') or []))}</p>"
                       if pw.get('apis') else '')
                    + ("<p><b>Essential fixes</b>: " + html.escape('; '.join(fixes)) + "</p>"
                       if fixes else '')
                    + (f"<p>{link}</p>" if link else ''))
        if fixes:
            lines.append((f"{len(fixes)} essential fix{'es' if len(fixes) != 1 else ''}",
                          P['warning'], False))
    return lines, "".join(more)


# --------------------------------------------------------------------------
# Game menu — the one place every per-game action lives (⋮ and right-click)
# --------------------------------------------------------------------------

def install_fraction(g: dict) -> float | None:
    """How far Steam is with a download (None: unknown or not downloading)."""
    i = g.get('installing') or {}
    return min(1.0, i['done'] / i['total']) if i.get('total') else None


def play_label(g: dict) -> str:
    """What the Play button says: the truth about the game right now."""
    if g.get('incomplete'):
        return "Resume install"
    if not is_installed(g):
        if g.get('installing'):
            i = g['installing']
            if i.get('paused'):
                return "Download paused"
            if i.get('phase') in ('preallocating', 'verifying'):
                return steam_install_text(i)
            if i.get('phase') == 'installing':
                f = install_fraction(g)
                return f"Installing files {int(f * 100)}%" if f is not None else "Installing files…"
            f = install_fraction(g)
            return f"Installing {int(f * 100)}%" if f is not None else "Installing…"
        if g.get('install_requested'):
            return "Waiting for " + ("Steam" if g.get('source') == 'steam' else "Heroic")
        return "Install"
    if g.get('playing'):
        return "Playing"
    if g.get('launching'):
        return "Starting…"
    if g.get('busy'):
        return "Working…"
    return "Play"


def play_enabled(g: dict) -> bool:
    if g.get('incomplete'):
        return not g.get('resuming')
    if not is_installed(g):
        return bool(g.get('install_url')) and not g.get('installing') \
            and not g.get('install_requested')
    return bool(g.get('launcher')) and not g.get('playing') and not g.get('launching') \
        and not g.get('busy') and not g.get('stale')


def session_minutes(g: dict, now: datetime | None = None) -> int | None:
    """Minutes into the session of a running game (None when it isn't).
    The running poll lags 1 to 15 s, so it's only ever shown rounded."""
    t0 = g.get('session_start')
    if not g.get('playing') or t0 is None:
        return None
    return max(0, int(((now or datetime.now()) - t0).total_seconds() // 60))


def played_minutes(g: dict, now: datetime | None = None) -> int:
    """Play time with the running session counted in: the library's figure
    is only refreshed at the next load, so it's the larger of that and the
    time before the session plus the session so far."""
    cur = int(g.get('playtime_minutes') or 0)
    s = session_minutes(g, now)
    return cur if s is None else max(cur, int(g.get('session_base') or 0) + s)


def session_unlocks(items, since: datetime) -> list[dict]:
    """The achievements unlocked since `since` (a minute of slack for clocks
    and Steam's write delay), newest first. `items` is --achievements --json's
    list; an unlock with no time is never counted."""
    cut = since.timestamp() - 60
    out = [a for a in items or [] if a.get('unlocked') and a.get('time')
           and a['time'] >= cut]
    return sorted(out, key=lambda a: a['time'], reverse=True)


def now_playing(games: list[dict]) -> dict | None:
    """The game Now playing is about (the quick menu, Theatre's spotlight):
    of those running, the one that started last; else one that's starting."""
    playing = [g for g in games if g.get('playing')]
    if playing:
        return max(playing, key=lambda g: g.get('session_start') or datetime.min)
    return next((g for g in games if g.get('launching')), None)


def live_kicker(g: dict) -> str:
    """'NOW PLAYING · 42 MIN', or 'STARTING…' (as rich text: on a light
    theme the kicker over art is white, so a small green dot says live)."""
    if not g.get('playing'):
        return "STARTING…"
    mins = session_minutes(g)
    text = "NOW PLAYING" + (f"&nbsp;&nbsp;·&nbsp;&nbsp;{mins} MIN" if mins is not None else "")
    return (f"<span style='color:{P['success']}'>●</span>&nbsp;&nbsp;" if is_light() else "") \
        + text


def can_quick_play(g: dict) -> bool:
    """Whether a double click / A may start the game without its page:
    installed, finished and free to start (never an install or a resume)."""
    return is_installed(g) and not g.get('incomplete') and play_enabled(g)
