"""What Home's widgets say, without Qt: the System card's status and what it
covers, save backups, the pick's reason, a job's facts, this week against last."""

import time
from datetime import date, timedelta
from pathlib import Path

from nexus import smart
from nexus.features import has

from .fmt import fmt_ago, fmt_hours, fmt_size, names_text
from .moments import DISK_FULL


SAVE_EMPTY = "Nothing recorded for this game yet."


def save_rows(g: dict, facts: dict | None, sessions: int | None = None, owners=(),
              last: dict | None = None) -> list[tuple]:
    """Your save's rows for one game (w-91), each left out when it has
    nothing to say: ('big', play time), ('sub', 'Hades · 24 sessions'),
    ('bar', caption, value, share, tooltip) for Steam achievements and the
    HowLongToBeat main story (the bar is your play time against it, at most
    full), ('owners', friends, 'Ana, Ben +1 own it too') and ('last', 'Last
    unlock: … · 3 days ago') from an achievement {title, time}. With none of
    them: ('sub', name) and ('empty', SAVE_EMPTY)."""
    name = g.get('display_name') or g.get('slug') or ''
    minutes = g.get('playtime_minutes') or 0
    ach = g.get('achievements') if g.get('source') == 'steam' else None
    ach = ach if isinstance(ach, (list, tuple)) and len(ach) == 2 and ach[1] else None
    main = smart.main_hours((facts or {}).get(g.get('slug')))
    owners = list(owners or ())
    last_text = None
    if isinstance(last, dict) and last.get('title'):
        when = fmt_ago(last.get('time')) if last.get('time') else ''
        last_text = f"Last unlock: {last['title']}" + (f" · {when}" if when else '')
    sessions = sessions if isinstance(sessions, int) and sessions > 0 else None
    if not (minutes or sessions or ach or main or owners or last_text):
        return [('sub', name), ('empty', SAVE_EMPTY)]
    rows: list[tuple] = []
    if minutes:
        rows.append(('big', fmt_hours(minutes)))
    rows.append(('sub', " · ".join(
        [name] + ([f"{sessions} session{'s' if sessions != 1 else ''}"] if sessions else []))))
    if ach:
        rows.append(('bar', "Achievements", f"{ach[0]} of {ach[1]}",
                     max(0.0, min(1.0, ach[0] / ach[1])), "Unlocked on Steam"))
    if main:
        rows.append(('bar', "Main story", f"{main:g} h", min(1.0, minutes / 60 / main),
                     "HowLongToBeat's main story; the bar is your play time"))
    if owners:
        n = len(owners)
        rows.append(('owners', owners, f"{names_text([o.get('name') or '' for o in owners])} "
                                       f"own{'s' if n == 1 else ''} it too"))
    if last_text:
        rows.append(('last', last_text))
    return rows


def last_unlock(data) -> dict | None:
    """The newest unlocked achievement in an `--achievements <id> --json`
    answer (items carry unlocked and time), or None."""
    items = (data or {}).get('items') if isinstance(data, dict) else None
    got = [a for a in items or () if isinstance(a, dict) and a.get('unlocked')
           and isinstance(a.get('time'), (int, float)) and a.get('title')]
    return max(got, key=lambda a: a['time']) if got else None


def system_badge(active: int, problems: int, fails: int) -> tuple[str, str]:
    """The System icon's badge: running jobs first (accent), else health
    problems (danger when anything failed, else warning), else none."""
    if active:
        return str(active), 'accent'
    if problems:
        return str(problems), 'danger' if fails else 'warning'
    return '', 'accent'


FAIL_SHOWN_HOURS = 24      # a failed job is "the one thing" for this long (w-165)


def _notes(n: int) -> str:
    return f"{n} note{'s' if n != 1 else ''}"


def system_status(jobs: list[dict], disks: list[dict] | None, checks: list[dict] | None,
                  proton: dict | None, crash: dict | None = None) -> dict:
    """The Home System widget from plain data (w-165): `line`, the one quiet
    line, while nothing needs you; else `attention`, the one thing with its one
    action, above the four `tiles`. `jobs` are {title, state, step, progress
    (pct|None), active} and, for a failed one, {name, kind, detail, age (s),
    retry (nothing newer ran the same command)}; `disks` as from --library;
    `checks` from --doctor; `proton` the Proton page's info ({} while loading,
    None if the check never ran); `crash` a --report-pending row. One thing at
    a time, in this order: a native crash (Nexus itself went down last time),
    a running job, a failed job, a disk over 90 %, a failing check, a Proton
    update. Warnings (a warn check, a disk over 80 %) stay in the line, as
    notes. `covers` is what For you now must then leave out (say it once)."""
    tiles, attention = [], None
    running = [j for j in jobs if j.get('active')]
    failed = [j for j in jobs if j.get('state') == 'failed']
    again = [j for j in failed if j.get('retry') and j.get('age') is not None
             and j['age'] <= FAIL_SHOWN_HOURS * 3600]
    if running:
        tiles.append(('activity', 'activity', f"{len(running)} running",
                      running[0].get('title') or '', 'accent'))
    elif failed:
        tiles.append(('activity', 'activity', f"{len(failed)} failed",
                      failed[-1].get('title') or '', 'danger'))
    else:
        tiles.append(('activity', 'activity', "Idle", "Nothing running", 'muted'))
    real = [d for d in disks or [] if d.get('total')]
    fullest = max(real, key=lambda d: d['used'] / d['total']) if real else None
    if fullest:
        used = fullest['used'] / fullest['total']
        name = Path(fullest.get('path') or '/').name or fullest.get('path') or '/'
        tiles.append(('storage', 'storage', f"{fmt_size(fullest['free'])} free",
                      f"{name} · {int(used * 100)}% used",
                      'danger' if used > 0.9 else 'warning' if used > DISK_FULL else 'text'))
    else:
        tiles.append(('storage', 'storage', "Measuring…", "Disk space", 'muted'))
    if not checks:
        tiles.append(('health', 'health', "Checking…", "Health", 'muted'))
        bad = []
    else:
        bad = sorted((c for c in checks if c.get('status') in ('fail', 'warn')),
                     key=lambda c: c['status'] != 'fail')
        if bad:
            fails = any(c['status'] == 'fail' for c in bad)
            tiles.append(('health', 'health', f"{len(bad)} issue{'s' if len(bad) != 1 else ''}",
                          bad[0].get('title') or '', 'danger' if fails else 'warning'))
        else:
            tiles.append(('health', 'health', "All good", f"{len(checks)} checks passed",
                          'success'))
    ge = ((proton or {}).get('families') or {}).get('ge') or {}
    if not has('proton'):               # no Proton page on Windows
        ge = {}
    elif not proton:
        tiles.append(('proton', 'proton', "Checking…", "Proton", 'muted'))
    elif ge.get('update'):
        tiles.append(('proton', 'proton', "Update", f"{ge.get('latest')} is out", 'warning'))
    else:
        tiles.append(('proton', 'proton', "Up to date", proton.get('default') or 'Proton',
                      'success'))
    if crash and crash.get('kind') == 'native-crash' and crash.get('id'):
        n = int(crash.get('count') or 1)
        attention = {'key': 'report', 'glyph': 'fail', 'role': 'danger',
                     'text': ("Nexus stopped answering" if crash.get('freeze') else
                              "Nexus closed unexpectedly") + (f" ({n} times)" if n > 1 else ""),
                     'sub': "Report it: you see every line before anything is sent",
                     'crash': crash['id'], 'label': "Report", 'covers': ()}
    elif running:
        j = running[0]
        pct = j.get('progress')
        attention = {'key': 'activity', 'glyph': 'spinner', 'role': 'accent',
                     'text': j.get('title') or '',
                     'sub': " · ".join(x for x in (f"{pct}%" if pct is not None else '',
                                                   j.get('step') or '') if x),
                     'label': "Show", 'covers': ('running',), 'job': j.get('job')}
    elif again:
        j = again[-1]
        what = j.get('name') or j.get('title') or ''
        why = j.get('detail') or str(j.get('step') or '').removeprefix("Failed \u2014 ")
        attention = {'key': 'activity', 'glyph': 'fail', 'role': 'danger',
                     'text': f"Install failed: {what}" if j.get('kind') == 'install'
                     else f"{j.get('title') or what} failed",
                     'sub': why, 'action': 'retry', 'label': "Retry", 'covers': (),
                     'job': j.get('job')}
    elif fullest and fullest['used'] / fullest['total'] > 0.9:
        attention = {'key': 'storage', 'glyph': 'storage', 'role': 'danger',
                     'text': f"The '{tiles[1][3].split(' · ')[0]}' drive is almost full",
                     'sub': f"{fmt_size(fullest['free'])} left — see what can go",
                     'label': "Review", 'covers': ('disk',)}
    elif bad and bad[0]['status'] == 'fail':
        attention = {'key': 'health', 'glyph': 'fail', 'role': 'danger',
                     'text': bad[0].get('title') or '', 'sub': bad[0].get('fix') or '',
                     'label': "Open Health", 'covers': ('health',)}
    elif ge.get('update'):
        attention = {'key': 'proton', 'glyph': 'download', 'role': 'warning',
                     'text': f"{ge.get('latest')} is out",
                     'sub': "Installs next to your current builds", 'action': 'install-ge',
                     'latest': ge.get('latest'), 'label': f"Install {ge.get('latest')}",
                     'covers': ('proton',)}
    line = None
    if attention is None:
        free = f" · {fmt_size(fullest['free'])} free" if fullest else ''
        if not checks:
            line = {'text': "Checking your setup…", 'role': 'muted', 'glyph': 'activity',
                    'extra': ''}
        else:
            notes = len(bad) + (1 if fullest and fullest['used'] / fullest['total'] > DISK_FULL
                                else 0)
            deft = proton.get('default') if has('proton') and proton else None
            line = {'text': "All good" + (f" · {_notes(notes)}" if notes else '') + free,
                    'role': 'warning' if notes else 'success',
                    'glyph': 'warn' if notes else 'check',
                    'extra': " · ".join(x for x in (deft, f"{len(checks) - len(bad)} checks "
                                                           "passed") if x)}
    return {'tiles': [dict(zip(('key', 'glyph', 'value', 'caption', 'role'), t))
                      for t in tiles],
            'attention': attention, 'line': line}


def system_state(hub) -> dict:
    """system_status() from what the window holds now (no refresh, no ask)."""
    proton = getattr(getattr(hub, 'protonpage', None), 'info', None)
    return system_status(job_facts(hub.jobs.jobs), hub._disks,
                         getattr(hub.health, 'checks', []), proton,
                         getattr(hub, '_native_crash', None))


def system_covers(hub) -> tuple:
    """What the System card says on Home right now, for For you now to leave
    out (say it once, w-165): () when the card is hidden or all is fine."""
    item = next((i for i in getattr(hub.prefs, 'dashboard', None) or ()
                 if i.get('id') == 'system'), None)
    if item is None or item.get('hidden'):
        return ()
    att = system_state(hub)['attention']
    return tuple(att['covers']) if att else ()


# What a widget on Home already says (w-162, the "say it once" rule), read
# only while it is shown: kinds For you now leaves out, kinds that are off by
# default (the user's Kinds… on/off beats it), kinds folded into one line.
# The System card is dynamic (system_covers, w-165).
WIDGET_SAYS = {'friends': {'skip_kinds': ('friends',)},
               'stage': {'default_off': ('idle',)},
               'updates': {'one': ('update',)}}


def widgets_say(hub) -> dict:
    """The For you now filters from the widgets on Home right now."""
    items = getattr(hub.prefs, 'dashboard', None) or ()
    shown = {i.get('id') for i in items if not i.get('hidden')}
    out = {'skip': tuple(system_covers(hub)), 'skip_kinds': (), 'default_off': (), 'one': ()}
    for wid, say in WIDGET_SAYS.items():
        if wid in shown:
            for k, v in say.items():
                out[k] += v
    return out


def _name_of(g: dict) -> str:
    return g.get('display_name') or g.get('slug') or ''


# How Pick for me's note names a pool: (one, many).
PICK_NOUNS = {'any': ("game", "games"), 'short': ("quick game", "quick games"),
              'coop': ("co-op game", "co-op games"),
              'unfinished': ("unfinished game", "unfinished games"),
              'almost': ("game almost done", "games almost done"),
              'never': ("game never played", "games never played")}


def pick_note(vibe: str, n: int) -> str:
    """'From 21 games', 'From 7 co-op games', 'From 1 game almost done'."""
    one, many = PICK_NOUNS.get(vibe, PICK_NOUNS['any'])
    return f"From {n} {one if n == 1 else many}"


RETRY_KINDS = ('install', 'install-proton', 'task', 'tool')


def job_facts(jobs) -> list[dict]:
    """JobManager jobs as the plain dicts system_status() reads. A failed job
    is `retry`able when it is a kind Retry can run again and nothing newer ran
    the same command (it was retried, or fixed another way)."""
    out = []
    now = time.monotonic()
    jobs = list(jobs)
    for i, j in enumerate(jobs):
        prog = getattr(j, 'progress', None)
        pct = (int(100 * min(prog[0], prog[1]) / prog[1])
               if j.state == 'running' and prog and prog[1] else None)
        ended = getattr(j, 'ended', None)
        argv = list(getattr(j, 'argv', None) or ())
        retry = (j.state == 'failed' and getattr(j, 'kind', None) in RETRY_KINDS
                 and '--update-fetch' not in argv
                 and not any(list(getattr(k, 'argv', None) or ()) == argv for k in jobs[i + 1:]))
        out.append({'title': j.title, 'state': j.state, 'step': j.step, 'progress': pct,
                    'active': j.active, 'job': j, 'kind': getattr(j, 'kind', None),
                    'name': getattr(j, 'name', None), 'detail': getattr(j, 'detail', ''),
                    'age': now - ended if ended is not None else None, 'retry': retry})
    return out


WEEK_SAME_MIN = 30      # a week within this many minutes of last week's is "about the same"


def _iso_day(text, fallback: date) -> date:
    try:
        return date.fromisoformat(text)
    except (TypeError, ValueError):
        return fallback + timedelta(days=99)     # never inside a week back


def week_compare(this_min, last_to_date) -> str:
    """Your week against last week up to the same weekday (w-167): "" when
    neither has play; never a judgement, only the difference."""
    this_min, last_to_date = float(this_min or 0), float(last_to_date or 0)
    if this_min <= 0 and last_to_date <= 0:
        return ""
    diff = this_min - last_to_date
    if abs(diff) < WEEK_SAME_MIN:
        return "About the same as last week"
    return (f"+{fmt_hours(diff)} on last week" if diff > 0
            else f"{fmt_hours(-diff)} less than last week")


def _week_compare_scope(today_iso) -> str:
    try:
        wd = date.fromisoformat(today_iso).weekday()
    except (TypeError, ValueError):
        return "Compared with the same days last week"
    names = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
    return (f"Compared with {names[0]} last week, up to this time of day" if wd == 0
            else f"Compared with {names[0]} to {names[wd]} last week, up to this time of day")
