"""Steam games follow the base profile (w-239).

A Steam game opts in with one hook token in its Steam launch options
(localconfig.vdf, apps/<appid>/LaunchOptions), put just before %command%:

    A=1 game-performance /…/steam-hook/nexus-steam-hook 2694490 %command% -arg

The hook sources steam-hook/<appid>.sh, which Nexus generates from the base
profile merged with the user's own Steam line (their env keys, wrapper
programs and args win and are skipped), then runs the command. No data file
means a plain launch, so a game never breaks when Nexus forgets it.

State in DATA_DIR/steam_base.json:

    {"version": 1,
     "apps": {"<appid>": {"follow": true, "account": "<accountid>",
                          "state": "on|pending-on|pending-off|hand-edited",
                          "hook": "<hook path>", "orig": raw|null, "written": raw,
                          "rev": 7, "skipped": ["env:KEY", "wrapper:prog"], "at": iso}}}

`orig` is the raw (VDF-escaped) value before opt-in, null when there was no
key; `written` the value Nexus wrote. Off writes `orig` back when the line is
still `written`, else drops the token text alone, else leaves the line
(hand-edited). Steam files are written only with Steam closed; while it runs
the change waits as pending-* until --steam-base-flush. Every write for an
app goes to the account recorded at opt-in. Linux only (launch_profiles)."""

import json
import os
import re
import shlex
import sys
from datetime import datetime
from pathlib import Path

from .common import atomic_write, DATA_DIR, STEAM_ROOT
from .launchbase import load_base
from .launchprofile import (LaunchParseError, PERF_MODES, format_launch_options,
    parse_launch_options, split_wrappers)
from .steam import (_vdf_escape, _vdf_unescape, launch_options_raw, LocalConfigError,
    localconfig_path, resolve_steam_account, set_launch_options_raw, steam_is_running)

STATE_FILE = 'steam_base.json'
HOOK_NAME = 'nexus-steam-hook'
HOOK_SCRIPT = '''#!/bin/sh
# Nexus base profile for one Steam game. No data file = plain launch.
id="$1"; shift
case "$id" in ''|*[!0-9]*) exec "$@" ;; esac
f="$(dirname "$0")/$id.sh"
[ -r "$f" ] && . "$f"
exec "$@"
'''
SHORTCUT_MIN = 0x80000000           # non-Steam shortcuts: Nexus's own launch settings
_ENV_KEY = re.compile(r'^[A-Za-z_][A-Za-z0-9_]*$')
_FLATPAK = Path('.var/app/com.valvesoftware.Steam')


class TokenError(ValueError):
    """The hook token can't go into (or come out of) this line; says why."""


# ---------------------------------------------------------------------------
# State and files
# ---------------------------------------------------------------------------

def state_path() -> Path:
    return DATA_DIR / STATE_FILE


def load_state() -> dict:
    """The state; a missing or damaged file reads as no apps."""
    try:
        raw = json.loads(state_path().read_text(encoding='utf-8'))
    except (OSError, ValueError):
        raw = None
    if not isinstance(raw, dict) or not isinstance(raw.get('apps'), dict):
        return {'version': 1, 'apps': {}}
    raw.setdefault('version', 1)
    raw['apps'] = {str(k): v for k, v in raw['apps'].items() if isinstance(v, dict)}
    return raw


def _save_state(state: dict) -> None:
    state_path().parent.mkdir(parents=True, exist_ok=True)
    atomic_write(state_path(), json.dumps(state, indent=2))


def hook_dir() -> Path:
    """DATA_DIR/steam-hook; for Flatpak Steam a folder under its own
    ~/.var/app home, which is the same path inside its sandbox."""
    from nexus import platform
    home = Path.home()
    try:
        Path(STEAM_ROOT).relative_to(home / _FLATPAK)
    except ValueError:
        return DATA_DIR / 'steam-hook'
    return home / _FLATPAK / 'data' / f'nexus{platform.SUFFIX}' / 'steam-hook'


def hook_path() -> Path:
    return hook_dir() / HOOK_NAME


def ensure_hook() -> Path:
    """Write the hook (0755) when it is missing or differs; its path."""
    path = hook_path()
    try:
        same = path.read_text(encoding='utf-8') == HOOK_SCRIPT
    except (OSError, UnicodeDecodeError):
        same = False
    if not same:
        path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write(path, HOOK_SCRIPT)
    if (path.stat().st_mode & 0o777) != 0o755:
        os.chmod(path, 0o755)
    return path


def app_file(appid) -> Path:
    return hook_dir() / f'{appid}.sh'


# ---------------------------------------------------------------------------
# The token (pure)
# ---------------------------------------------------------------------------

def _is_id(s) -> bool:
    """ASCII digits only (str.isdigit takes '²', which int() refuses)."""
    return bool(re.fullmatch(r'[0-9]+', str(s)))


def _token_at(raw: str | None, tok: str) -> list[int]:
    """Where `tok + ' '` starts in `raw` as whole words: at the start or
    after whitespace, so a longer hook path that ends the same never counts."""
    raw, needle, out, i = raw or '', tok + ' ', [], 0
    while (i := raw.find(needle, i)) >= 0:
        if i == 0 or raw[i - 1].isspace():
            out.append(i)
        i += 1
    return out


def _drop_token(raw: str, tok: str, at: int) -> str:
    return raw[:at] + raw[at + len(tok) + 1:]


def token(hook, appid) -> str:
    """The raw (VDF-escaped) text the hook takes in a LaunchOptions value."""
    return f'{_vdf_escape(shlex.quote(str(hook)))} {appid}'


def find_tokens(raw: str | None) -> list[tuple[str, str]]:
    """(hook path, appid) of every hook token in a raw value, whatever the
    hook's folder: a word named nexus-steam-hook followed by a number."""
    try:
        toks = shlex.split(_vdf_unescape(raw or ''))
    except ValueError:
        return []
    return [(t, toks[i + 1]) for i, t in enumerate(toks[:-1])
            if os.path.basename(t) == HOOK_NAME and _is_id(toks[i + 1])]


def insert_token(raw: str | None, tok: str) -> str:
    """`raw` with `tok + ' '` put just before its %command% (one is added
    when the line has none: Steam passes such a line to the game as args).
    Unchanged when it already holds `tok`; TokenError for two %command% or a
    hook token for this game that isn't `tok`."""
    raw = raw or ''
    if _token_at(raw, tok):
        return raw
    appid = tok.rsplit(' ', 1)[-1]
    if any(a == appid for _h, a in find_tokens(raw)):
        raise TokenError("its Steam launch options already have a Nexus hook from "
                         "another folder")
    n = raw.count('%command%')
    if n > 1:
        raise TokenError("its Steam launch options have %command% twice")
    if n == 1:
        return raw.replace('%command%', f'{tok} %command%', 1)
    return f'{tok} %command% {raw}' if raw.strip() else f'{tok} %command%'


def remove_token(raw: str | None, tok: str, orig: str | None,
                 written: str | None) -> tuple[str, str | None]:
    """(how, value) for turning a game off:
    'restored' -> `orig` exactly (None: drop the key), the line is still what
    Nexus wrote; 'removed' -> the line minus the token text, the user changed
    it since; 'gone' -> no token, nothing to write; 'hand-edited' -> the token
    was changed by hand, leave the line."""
    if raw == written and written is not None:
        return 'restored', orig
    at = _token_at(raw, tok)
    if len(at) == 1:
        return 'removed', _drop_token(raw, tok, at[0])
    if not at and not any(a == tok.rsplit(' ', 1)[-1] for _h, a in find_tokens(raw)):
        return 'gone', raw
    return 'hand-edited', raw


# ---------------------------------------------------------------------------
# The per-app file
# ---------------------------------------------------------------------------

def user_profile(raw: str | None) -> dict:
    """The user's own Steam line (raw, VDF-escaped) as a profile, without the
    hook token. A line that doesn't parse counts as empty."""
    try:
        prof = parse_launch_options(_vdf_unescape(raw or ''))
    except LaunchParseError:
        return {'proton': None, 'env': [], 'wrappers': [], 'args': []}
    w, out, i = prof['wrappers'], [], 0
    while i < len(w):
        if os.path.basename(w[i]) == HOOK_NAME and i + 1 < len(w) and _is_id(w[i + 1]):
            i += 2
            continue
        out.append(w[i])
        i += 1
    prof['wrappers'] = out
    return prof


def _programs(wrappers: list[str]) -> set[str]:
    from nexus.launchedit import WRAPPER_RANK
    names = {os.path.basename(seg[0]) for seg in split_wrappers(wrappers)}
    return names | {os.path.basename(t) for t in wrappers if os.path.basename(t) in WRAPPER_RANK}


def merge(user: dict, base: dict) -> tuple[dict, list[str]]:
    """What the per-app file adds to the user's Steam line: the base without
    the env keys, wrapper programs (a power mode counts as one family) and
    args the user already has; the base's Proton never (Steam's choice
    stays). Returns (profile, skipped) with skipped as 'env:KEY',
    'wrapper:prog', 'arg:x'."""
    skipped: list[str] = []
    mine_env = {k for k, _v in user.get('env') or []}
    env = []
    for k, v in base.get('env') or []:
        if k in mine_env or not _ENV_KEY.match(k):
            skipped.append(f'env:{k}')
        else:
            env.append([k, v])
    progs = _programs(list(user.get('wrappers') or []))
    perf = bool(progs & set(PERF_MODES))
    wrappers: list[str] = []
    for seg in split_wrappers(list(base.get('wrappers') or [])):
        prog = os.path.basename(seg[0])
        if prog in progs or (perf and prog in PERF_MODES):
            skipped.append(f'wrapper:{prog}')
        else:
            wrappers += seg
    mine_args = list(user.get('args') or [])
    args = []
    for a in base.get('args') or []:
        if a in mine_args:
            skipped.append(f'arg:{a}')
        else:
            args.append(a)
    return {'proton': None, 'env': env, 'wrappers': wrappers, 'args': args}, skipped


def render_sh(appid, prof: dict, rev: int) -> str:
    """The data file the hook sources: env only where the caller's
    environment hasn't set it, then the wrappers around the command and the
    args after it."""
    lines = [f'# Nexus base profile for Steam app {appid}, rev {rev}. Generated by Nexus; '
             'edits are overwritten.']
    for k, v in prof.get('env') or []:
        if _ENV_KEY.match(k):
            lines.append(f'[ -n "${{{k}+x}}" ] || export {k}={shlex.quote(str(v))}')
    wrappers, args = prof.get('wrappers') or [], prof.get('args') or []
    if wrappers or args:
        lines.append(' '.join(['set --', *map(shlex.quote, wrappers), '"$@"',
                               *map(shlex.quote, args)]))
    return '\n'.join(lines) + '\n'


def _plan(appid, raw: str | None) -> tuple[dict, list[str], int]:
    base = load_base()                      # never ensure_base: reading creates nothing
    prof, skipped = merge(user_profile(raw), base.get('profile') or {})
    return prof, skipped, int(base.get('rev') or 0)


def write_app_file(appid, raw: str | None) -> dict:
    """(Re)generate <appid>.sh for the user's current Steam line; {rev, skipped}."""
    prof, skipped, rev = _plan(appid, raw)
    path = app_file(appid)
    path.parent.mkdir(parents=True, exist_ok=True)
    text = render_sh(appid, prof, rev)
    try:
        same = path.read_text(encoding='utf-8') == text
    except (OSError, UnicodeDecodeError):
        same = False
    if not same:
        atomic_write(path, text)
    return {'rev': rev, 'skipped': skipped}


def follower_count() -> int:
    """Steam games that follow the base (on, or waiting for Steam to close)."""
    return sum(1 for e in load_state()['apps'].values()
               if e.get('follow') and e.get('state') in ('on', 'pending-on'))


def regen_all() -> int:
    """After a base edit: regenerate every Steam follower's <appid>.sh from
    its current Steam line. Reads localconfig.vdf, never writes Steam files.
    How many files were written."""
    from nexus import features
    if not features.has('launch_profiles'):
        return 0
    state = load_state()
    todo = {a: e for a, e in state['apps'].items()
            if e.get('follow') and e.get('state') in ('on', 'pending-on')}
    if not todo:
        return 0
    n = 0
    for aid, e in todo.items():
        try:
            raw = launch_options_raw(localconfig_path(e['account']), aid)[0]
        except (LocalConfigError, OSError, KeyError):
            raw = e.get('orig')                  # unreadable now: the line we recorded
        try:
            e.update(write_app_file(aid, raw))
        except OSError:
            continue
        n += 1
    try:
        _save_state(state)
    except OSError:
        pass                                      # the files are right; rev shows next time
    return n


def drop_app_file(appid) -> None:
    try:
        app_file(appid).unlink()
    except FileNotFoundError:
        pass


# ---------------------------------------------------------------------------
# Opt in and out
# ---------------------------------------------------------------------------

def _now() -> str:
    return datetime.now().isoformat(timespec='seconds')


def _name(appid) -> str:
    from nexus import steamlib
    try:
        app = steamlib.installed_app(STEAM_ROOT, int(appid))
    except (OSError, ValueError):
        app = None
    return (app or {}).get('name') or f'Steam app {appid}'


def _account() -> str | None:
    acc, _why = resolve_steam_account()
    return str(acc['accountid']) if acc else None


def _write_on(appid: str, e: dict, save) -> str:
    """Put the token in (Steam closed). Updates `e`; the message. `save()`
    stores the state with `e` in it: called before the Steam write (the
    entry as pending-on with its orig, so a failure after the write still
    knows what to restore) and after it."""
    path = localconfig_path(e['account'])
    raw, _span, has_block = launch_options_raw(path, appid)
    if not has_block:
        raise LocalConfigError("Steam has no settings for it yet. Start it from Steam once "
                               "first")
    tok = token(ensure_hook(), appid)
    new = insert_token(raw, tok)
    e.update(write_app_file(appid, raw), hook=str(hook_path()))
    if new == raw:                                    # already there
        if 'orig' not in e or e.get('written') != raw:
            # Hooked without a record of the line before (state lost): the
            # line minus the token launches the same way in Steam.
            e['orig'] = _drop_token(raw, tok, _token_at(raw, tok)[0])
        e['written'] = raw
    else:
        e.update(orig=raw, written=new, state='pending-on', at=_now())
        save()                                        # written ahead
        set_launch_options_raw(path, appid, raw, new)
    e['state'], e['at'] = 'on', _now()
    save()
    return "follows the base profile in Steam"


def _write_off(appid: str, e: dict) -> tuple[bool, str]:
    """Take the token out (Steam closed). (done, message); not done leaves
    the line and marks the app hand-edited."""
    path = localconfig_path(e['account'])
    raw, _span, has_block = launch_options_raw(path, appid)
    tok = token(e.get('hook') or hook_path(), appid)
    how, new = remove_token(raw, tok, e.get('orig'), e.get('written'))
    if how == 'hand-edited':
        e['state'] = 'hand-edited'
        return False, ("its Steam launch options were changed by hand around the Nexus hook. "
                       "Left as they are: remove the nexus-steam-hook part in Steam › "
                       "Properties")
    if has_block and how in ('restored', 'removed'):
        set_launch_options_raw(path, appid, raw, new)
    return True, ("is back to its own Steam launch options" if how == 'restored'
                  else "no longer follows the base profile")


def _apply(appid: str, e: dict, on: bool, save) -> tuple[bool, str]:
    try:
        if on:
            return True, _write_on(appid, e, save)
        return _write_off(appid, e)
    except (LocalConfigError, TokenError) as err:
        return False, str(err)
    except OSError as err:
        return False, f"couldn't write Nexus's files ({err.strerror or err})"


def _parse_ids(appids) -> list[str]:
    ids = [str(a).strip() for a in (appids.split(',') if isinstance(appids, str) else appids)]
    ids = [a for a in ids if a]
    if not ids or not all(_is_id(a) for a in ids):
        raise ValueError("APPIDS is a Steam appid, a comma list of them, or 'all' with off")
    return list(dict.fromkeys(str(int(a)) for a in ids))


def set_follow(appids, on: bool, force: bool = False) -> list[tuple[str, bool, str]]:
    """Opt Steam games in or out. `appids`: ids, a comma list, or 'all' (off
    only: every game Nexus hooked). With Steam running the change waits as
    pending (written by flush()). (appid, ok, message) per game. `force`
    passes the eligibility checks (w-241)."""
    state = load_state()
    apps = state['apps']
    if appids == 'all':
        if on:
            raise ValueError("'all' only goes with off")
        ids = list(apps)
    else:
        ids = _parse_ids(appids)
    running = steam_is_running()
    out = []
    for aid in ids:
        if int(aid) >= SHORTCUT_MIN:
            out.append((aid, False, "is a Nexus shortcut, use its own launch settings"))
            continue
        e = apps.get(aid)
        if on:
            if e is None:
                acc = _account()
                if acc is None:
                    out.append((aid, False, "no Steam account found"))
                    continue
                e = {'account': acc}
            e = dict(e, follow=True)                 # a copy: a failure leaves the state as it was

            def save(aid=aid, e=e):
                apps[aid] = e
                _save_state(state)
            if not running:
                ok, msg = _apply(aid, e, True, save)  # already on: re-checks, writes nothing
            elif e.get('state') in ('on', 'pending-off'):
                e['state'] = 'on'                    # the token is still in the line
                ok, msg = True, "follows the base profile in Steam"
            else:
                ok, msg = _pending(aid, e, 'pending-on')
            if ok and running:
                ok, msg = _commit(state, lambda aid=aid, e=e: apps.__setitem__(aid, e), msg)
        else:
            if e is None:
                out.append((aid, True, "doesn't follow the base profile"))
                continue
            e = dict(e)
            if e.get('state') == 'pending-on' and 'written' not in e:    # never written
                ok, msg = _commit(state, lambda aid=aid: apps.pop(aid, None),
                                  "no longer follows the base profile")
                if ok:
                    drop_app_file(aid)
            elif running:
                ok, msg = _pending(aid, e, 'pending-off')
                e['follow'] = False
                if ok:
                    ok, msg = _commit(state, lambda aid=aid, e=e: apps.__setitem__(aid, e), msg)
            else:
                ok, msg = _apply(aid, e, False, None)
                if ok:
                    ok, msg = _commit(state, lambda aid=aid: apps.pop(aid, None), msg)
                    if ok:
                        drop_app_file(aid)
                elif e.get('state') == 'hand-edited':
                    _commit(state, lambda aid=aid, e=e: apps.__setitem__(aid, e), msg)
        out.append((aid, ok, msg))
    return out


def _commit(state: dict, change, msg: str) -> tuple[bool, str]:
    """Apply `change` to the state and save it; (ok, msg)."""
    change()
    try:
        _save_state(state)
    except OSError as err:
        return False, f"couldn't save Nexus's state ({err.strerror or err})"
    return True, msg


def _pending(aid: str, e: dict, st: str) -> tuple[bool, str]:
    """Steam is running: remember the change, write the data file now (it
    only matters once the token is in), the line when Steam has closed."""
    if st == 'pending-on':
        try:
            raw, _span, has_block = launch_options_raw(localconfig_path(e['account']), aid)
        except LocalConfigError as err:
            return False, str(err)
        if not has_block:
            return False, "Steam has no settings for it yet. Start it from Steam once first"
        ensure_hook()
        e.update(write_app_file(aid, raw), hook=str(hook_path()))
    e['state'], e['at'] = st, _now()
    return True, ("Steam is running: Nexus changes its Steam launch options once Steam "
                  "has closed")


def flush() -> dict:
    """Write pending changes when Steam is closed, and put the hook back if
    it went missing. {written, pending, failed: [(appid, message)]}."""
    state = load_state()
    apps = state['apps']
    out = {'written': 0, 'pending': 0, 'failed': []}
    if apps:
        ensure_hook()
    todo = [a for a, e in apps.items() if e.get('state') in ('pending-on', 'pending-off')]
    if not todo:
        return out
    if steam_is_running():
        out['pending'] = len(todo)
        return out
    for aid in todo:
        e = dict(apps[aid])
        on = e['state'] == 'pending-on'

        def save(aid=aid, e=e):
            apps[aid] = e
            _save_state(state)
        ok, msg = _apply(aid, e, on, save)
        if ok and not on:
            ok, msg = _commit(state, lambda aid=aid: apps.pop(aid, None), msg)
            if ok:
                drop_app_file(aid)
        elif not ok and e.get('state') == 'hand-edited':
            _commit(state, lambda aid=aid, e=e: apps.__setitem__(aid, e), msg)
        if ok:
            out['written'] += 1
        else:
            out['failed'].append((aid, msg))
    return out


# ---------------------------------------------------------------------------
# Status (read-only)
# ---------------------------------------------------------------------------

def _effective(user: dict, prof: dict) -> str:
    return format_launch_options({
        'env': [*(user.get('env') or []), *prof['env']],
        'wrappers': [*(user.get('wrappers') or []), *prof['wrappers']],
        'args': [*(user.get('args') or []), *prof['args']]})


def status(appid=None) -> dict:
    """--steam-base-status. One game: {appid, name, follow, state, pending,
    steam_running, rev, skipped, line, account, at}; state 'off' when it
    doesn't follow, line = what it runs with (the user's Steam line plus what
    the per-app file adds, without the hook). No appid: {steam_running, hook,
    apps: {appid: state entry}}. Reads only; creates nothing."""
    state = load_state()
    running = steam_is_running()
    if appid is None:
        return {'steam_running': running, 'hook': str(hook_path()), 'apps': state['apps']}
    aid = str(int(appid))
    e = state['apps'].get(aid) or {}
    acc = e.get('account') or _account()
    raw = None
    if acc:
        try:
            raw = launch_options_raw(localconfig_path(acc), aid)[0]
        except LocalConfigError:
            raw = None
    prof, skipped, rev = _plan(aid, raw)
    st = e.get('state') or 'off'
    return {'appid': aid, 'name': _name(aid), 'follow': bool(e.get('follow')), 'state': st,
            'pending': st.startswith('pending'), 'steam_running': running,
            'rev': e.get('rev', rev), 'skipped': skipped,
            'line': _effective(user_profile(raw), prof), 'account': acc, 'at': e.get('at')}


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------

def cmd_steam_base(appids: str, value: str, force: bool = False) -> None:
    """--steam-base APPIDS on|off. Exit 1 when a game was refused or left."""
    v = (value or '').strip().lower()
    if v not in ('on', 'off'):
        print("--steam-base takes on or off.", file=sys.stderr)
        sys.exit(2)
    target = 'all' if appids.strip().lower() == 'all' else appids
    try:
        if target != 'all':
            _parse_ids(target)
        elif v == 'on':
            raise ValueError("'all' only goes with off")
    except ValueError as e:
        print(f"--steam-base: {e}.", file=sys.stderr)
        sys.exit(2)
    flush()
    results = set_follow(target, v == 'on', force=force)
    if not results:
        print("No Steam game follows the base profile.")
    for aid, ok, msg in results:
        print(f"{'' if ok else '[!] '}{_name(aid)}: {msg}.", file=sys.stdout if ok else sys.stderr)
    if not all(ok for _a, ok, _m in results):
        sys.exit(1)


def cmd_steam_base_status(appid: str | None, as_json: bool = False) -> None:
    if appid and not _is_id(appid.strip()):
        print("--steam-base-status takes a Steam appid.", file=sys.stderr)
        sys.exit(2)
    info = status(appid or None)
    if as_json:
        print(json.dumps(info))
        return
    if appid:
        print(f"{info['name']}: {info['state']}")
        print(f"  Runs with: {info['line'] or '(no options)'}")
        if info['skipped']:
            print(f"  Its own Steam options win over: {', '.join(info['skipped'])}")
        return
    if not info['apps']:
        print("No Steam game follows the base profile.")
    for aid, e in info['apps'].items():
        print(f"{_name(aid)} ({aid}): {e.get('state')}")


def cmd_steam_base_flush(as_json: bool = False) -> None:
    out = flush()
    if as_json:
        print(json.dumps(out))
    else:
        if out['written']:
            print(f"Updated the Steam launch options of {out['written']} game(s).")
        if out['pending']:
            print(f"Steam is running: {out['pending']} game(s) wait until it has closed.")
        for aid, msg in out['failed']:
            print(f"[!] {_name(aid)}: {msg}.", file=sys.stderr)
    if out['failed']:
        sys.exit(1)
