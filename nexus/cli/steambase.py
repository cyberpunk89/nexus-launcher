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
from .steam import (_read_compat_mapping, _VDF_UNESCAPE, _vdf_escape, _vdf_unescape,
    launch_options_containing, launch_options_raw, LocalConfigError, localconfig_path,
    resolve_steam_account, set_launch_options_raw, steam_is_running)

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


def is_flatpak() -> bool:
    """Steam is the Flatpak (its root under ~/.var/app/com.valvesoftware.Steam)."""
    try:
        Path(STEAM_ROOT).relative_to(Path.home() / _FLATPAK)
    except ValueError:
        return False
    return True


def hook_dir() -> Path:
    """DATA_DIR/steam-hook; for Flatpak Steam a folder under its own
    ~/.var/app home, which is the same path inside its sandbox."""
    from nexus import platform
    if not is_flatpak():
        return DATA_DIR / 'steam-hook'
    return Path.home() / _FLATPAK / 'data' / f'nexus{platform.SUFFIX}' / 'steam-hook'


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
    """Where `tok` starts in `raw` as whole words: at the start or after
    whitespace, and followed by whitespace or the end, so a longer hook path
    that ends the same, or a longer appid, never counts."""
    raw, out, i = raw or '', [], 0
    while (i := raw.find(tok, i)) >= 0:
        j = i + len(tok)
        if (i == 0 or raw[i - 1].isspace()) and (j == len(raw) or raw[j].isspace()):
            out.append(i)
        i += 1
    return out


def _drop_token(raw: str, tok: str, at: int) -> str:
    """`raw` without the token at `at` and one whitespace next to it."""
    j = at + len(tok)
    if j < len(raw):
        return raw[:at] + raw[j + 1:]
    return raw[:max(at - 1, 0)]


def token(hook, appid) -> str:
    """The raw (VDF-escaped) text the hook takes in a LaunchOptions value."""
    return f'{_vdf_escape(shlex.quote(str(hook)))} {appid}'


def _words(raw: str) -> list[tuple[str, int, int]]:
    """The shell words of a raw (VDF-escaped) value as (word, start, end),
    start/end in `raw`: VDF escapes undone, then POSIX quoting as shlex.split
    reads it. [] when a quote isn't closed."""
    chars, pos, i = [], [], 0
    while i < len(raw):
        if raw[i] == '\\' and i + 1 < len(raw) and raw[i + 1] in _VDF_UNESCAPE:
            chars.append(_VDF_UNESCAPE[raw[i + 1]])
            pos.append(i)
            i += 2
            continue
        chars.append(raw[i])
        pos.append(i)
        i += 1
    pos.append(len(raw))
    words, k, n = [], 0, len(chars)
    while k < n:
        if chars[k].isspace():
            k += 1
            continue
        start, w, q = k, [], None
        while k < n:
            c = chars[k]
            if q is None:
                if c.isspace():
                    break
                if c in '\'"':
                    q = c
                elif c == '\\' and k + 1 < n:
                    w.append(chars[k + 1])
                    k += 1
                else:
                    w.append(c)
            elif q == "'":
                if c == "'":
                    q = None
                else:
                    w.append(c)
            elif c == '"':
                q = None
            elif c == '\\' and k + 1 < n and chars[k + 1] in '"\\':
                w.append(chars[k + 1])
                k += 1
            else:
                w.append(c)
            k += 1
        if q is not None:
            return []
        words.append((''.join(w), pos[start], pos[k]))
    return words


def token_spans(raw: str | None) -> list[tuple[str, str, int, int]]:
    """(hook path, appid, start, end) of every hook token in a raw value,
    whatever the hook's folder or quoting: a word named nexus-steam-hook
    followed by a number. raw[start:end] is the token's exact text."""
    ws = _words(raw or '')
    return [(w, ws[i + 1][0], s, ws[i + 1][2]) for i, (w, s, _e) in enumerate(ws[:-1])
            if os.path.basename(w) == HOOK_NAME and _is_id(ws[i + 1][0])]


def find_tokens(raw: str | None) -> list[tuple[str, str]]:
    """(hook path, appid) of every hook token in a raw value."""
    return [(h, a) for h, a, _s, _e in token_spans(raw)]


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
    if not at and not any(a == tok.split()[-1] for _h, a in find_tokens(raw)):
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


def merge(user: dict, base: dict, flatpak: bool = False) -> tuple[dict, list[str]]:
    """What the per-app file adds to the user's Steam line: the base without
    the env keys, wrapper programs (a power mode counts as one family) and
    args the user already has; the base's Proton never (Steam's choice
    stays). Flatpak Steam gets no base wrapper at all: the host's programs
    aren't in its sandbox. Returns (profile, skipped) with skipped as
    'env:KEY', 'wrapper:prog', 'arg:x', 'flatpak:prog'."""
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
        if flatpak:
            skipped.append(f'flatpak:{prog}')
        elif prog in progs or (perf and prog in PERF_MODES):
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
    prof, skipped = merge(user_profile(raw), base.get('profile') or {}, is_flatpak())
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
# Which games may follow (w-241)
# ---------------------------------------------------------------------------

_AC_DIRS = (('easyanticheat', 'Easy Anti-Cheat'), ('battleye', 'BattlEye'))
_LINUX_EXT = ('', '.x86_64', '.x86', '.bin', '.sh')


def _manifest_name(appid: int) -> str | None:
    """An app's name from its appmanifest in any library, tools included
    (steamlib.installed_app leaves tools out). None when none has it."""
    from nexus import steamlib
    for lib in steamlib.library_folders(Path(STEAM_ROOT)):
        acf = lib / 'steamapps' / f'appmanifest_{appid}.acf'
        if acf.is_file():
            return steamlib._ci(steamlib._ci(steamlib._load_vdf(acf), 'AppState'), 'name') or ''
    return None


def _anticheats(appid: int, install_dir: str | None) -> list[str]:
    """The anti-cheats a game uses: from the cached Are We Anti-Cheat Yet
    list (never fetched), else an EasyAntiCheat/ or BattlEye/ folder in it."""
    from nexus import compat
    listed = [str(a) for a in ((compat.anticheat_cached(appid) or {}).get('anticheats') or [])
              if a]
    if listed:
        return listed
    try:
        names = os.listdir(install_dir) if install_dir else []
    except OSError:
        names = []
    return sorted({label for n in names for pre, label in _AC_DIRS
                   if n.lower().startswith(pre)})          # EasyAntiCheat_EOS, BattlEye_x64


def _linux_build(install_dir: str | None) -> bool:
    """The game folder holds a Linux program at its top (an ELF file or a
    .sh) and no .exe: the game Steam runs there is native."""
    try:
        entries = list(os.scandir(install_dir)) if install_dir else []
    except OSError:
        return False
    names = [e.name.lower() for e in entries]
    if any(n.endswith(('.exe', '.dll')) for n in names):
        return False
    for ent in entries[:200]:
        ext = os.path.splitext(ent.name)[1].lower()
        if ext not in _LINUX_EXT:
            continue
        try:
            if not ent.is_file():
                continue
            if ext == '.sh':
                return True
            with open(ent.path, 'rb') as f:
                if f.read(4) == b'\x7fELF':
                    return True
        except OSError:
            continue
    return False


def _ge_suggestion() -> str:
    """Where to switch a game to Proton GE, naming the newest installed build."""
    from nexus import protons as PR
    from .runner import list_protons
    try:
        have = [n for n in list_protons() if PR.family_of(n) == 'ge']
    except OSError:
        have = []
    if have:
        return (f"Try Proton GE for it: Steam › Properties › Compatibility › "
                f"{max(have, key=PR.version_key)}")
    return ("Install GE-Proton (Settings › Proton), then pick it in Steam › Properties › "
            "Compatibility")


_LOOKUP = object()


def eligibility(appid, app=_LOOKUP, mapping=None) -> dict:
    """Whether a Steam game may follow the base profile: {ok, reason, text,
    suggestion}. reason: None, 'shortcut', 'tool', 'not-installed', 'native'
    (no Proton prefix, no per-game Proton in Steam (the global default
    doesn't count) and a Linux program in its folder), 'no-prefix' (the
    same without that program: maybe a game never run yet), 'anticheat'
    (with a Proton GE suggestion, nothing is
    written), 'dev' (a NEXUS_PROFILE copy: the hook would point at its own
    data). `--force` passes all but 'shortcut'. Read-only, no network."""
    from nexus import platform, steamlib

    def no(reason, text, suggestion=None):
        return {'ok': False, 'reason': reason, 'text': text, 'suggestion': suggestion}
    aid = int(appid)
    if aid >= SHORTCUT_MIN:
        return no('shortcut', "is a Nexus shortcut, use its own launch settings")
    if app is _LOOKUP:
        app = steamlib.installed_app(Path(STEAM_ROOT), aid)
    if steamlib.is_tool(aid, (app or {}).get('name') or _manifest_name(aid) or ''):
        return no('tool', "is a Steam tool, not a game")
    if app is None:
        return no('not-installed', "isn't installed in Steam")
    mapped = ((_read_compat_mapping() if mapping is None else mapping).get(str(aid))
              or '').strip()
    if not mapped and not Path(app['compatdata']).is_dir():
        if _linux_build(app.get('install_dir')):
            return no('native', "is a native Linux game: the base profile is for games that "
                                "run with Proton")
        return no('no-prefix', "Nexus can't tell it runs through Proton yet: start it from "
                               "Steam once")
    ac = _anticheats(aid, app.get('install_dir'))
    if ac:
        return no('anticheat', f"uses {' and '.join(ac)}: Nexus leaves it alone",
                  _ge_suggestion())
    if platform.PROFILE:
        return no('dev', f"this is the {platform.PROFILE} copy of Nexus, so the hook would "
                         f"point at its own data. Use --force to opt in anyway")
    return {'ok': True, 'reason': None, 'text': '', 'suggestion': None}


def _refusal(el: dict) -> str:
    return el['text'] + (f". {el['suggestion']}" if el.get('suggestion') else '')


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
    tok = e.get('token') or token(e.get('hook') or hook_path(), appid)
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


def set_follow(appids, on: bool, force: bool = False) -> list[tuple[str, bool | None, str]]:
    """Opt Steam games in or out. `appids`: ids, a comma list, or 'all' (off
    only: every game Nexus hooked, and every hook token found in Steam). With
    Steam running the change waits as pending (written by flush()).
    (appid, ok, message) per game: ok None = refused (not offered, see
    eligibility(); `force` passes those checks), False = it failed. 'all'
    adds ('Steam account N', False, why) for an account Nexus can't read.
    A dev copy (NEXUS_PROFILE) only removes tokens that run its own hook."""
    state = load_state()
    apps = state['apps']
    if appids == 'all':
        if on:
            raise ValueError("'all' only goes with off")
        ids = list(apps)
    else:
        ids = _parse_ids(appids)
    scanned, bad = ([], []) if on else _scan()    # off also clears tokens Nexus lost track of
    from nexus import platform
    foreign = [h for h in scanned if platform.PROFILE and not _own(h)]
    scanned = [h for h in scanned if h not in foreign]
    if appids == 'all':
        ids += list(dict.fromkeys(h['appid'] for h in scanned + foreign if h['appid'] not in apps))
    running = steam_is_running()
    out = []
    for aid in ids:
        if int(aid) >= SHORTCUT_MIN:
            out.append((aid, None, "is a Nexus shortcut, use its own launch settings"))
            continue
        e = apps.get(aid)
        if on and not force:
            el = eligibility(aid)
            if not el['ok']:
                out.append((aid, None, _refusal(el)))
                continue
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
            mine = (str((e or {}).get('account')), str((e or {}).get('hook') or hook_path()))
            strays = [h for h in scanned if h['appid'] == aid
                      and (e is None or (h['account'], h['hook']) != mine)]
            others = [(aid, True, f"its Steam hook in account {h['account']} belongs to "
                                  f"another copy of Nexus ({h['hook']}): left alone")
                      for h in foreign if h['appid'] == aid]
            if e is None:
                if not strays:
                    out += others or [(aid, True, "doesn't follow the base profile")]
                    continue
                h = strays.pop(0)                    # a token with no entry: off by its text
                e = {'follow': False, 'account': h['account'], 'hook': h['hook'],
                     'token': h['text']}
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
            if strays and ok:
                ok, msg = _strip_strays(aid, strays, running, msg)
            out.append((aid, ok, msg))
            out += others
            continue
        out.append((aid, ok, msg))
    if appids == 'all':
        out += [(f'Steam account {acc}', False, f"Nexus can't read its launch options ({why}), "
                 "so hooks in it were left") for acc, why in bad]
    return out


def _own(h: dict) -> bool:
    """The token runs this copy's own hook folder."""
    return Path(h['hook']).parent == hook_dir()


def _strip_strays(aid: str, strays: list[dict], running: bool, msg: str) -> tuple[bool, str]:
    """Take this game's other hook tokens (other accounts, other folders)
    out of Steam by their exact text, Steam closed. (ok, message)."""
    if running:
        return False, (f"{msg}. Steam is running: turn it off again once Steam has closed "
                       f"to clear its other Steam accounts")
    for h in strays:
        ok, why = _apply(aid, {'account': h['account'], 'hook': h['hook'], 'token': h['text']},
                         False, None)
        if not ok:
            return False, f"{msg}, but not for Steam account {h['account']}: {why}"
    return True, msg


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
    if apps or (not hook_path().is_file()
                and any(h['hook'] == str(hook_path()) for h in hooked_apps())):
        ensure_hook()                             # Doctor's Restore for a hook that went missing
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
    steam_running, rev, skipped, line, account, at, eligible}; eligible is
    eligibility() plus reason 'no-block' (never started from Steam), and
    skipped may hold 'flatpak:prog' (dropped for Flatpak Steam); state 'off' when it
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
    raw, has_block = None, True
    if acc:
        try:
            raw, _span, has_block = launch_options_raw(localconfig_path(acc), aid)
        except LocalConfigError:
            raw = None
    prof, skipped, rev = _plan(aid, raw)
    st = e.get('state') or 'off'
    el = eligibility(aid)
    if el['ok'] and not has_block and not e:
        el = {'ok': False, 'reason': 'no-block', 'suggestion': None,
              'text': "Steam has no settings for it yet. Start it from Steam once first"}
    return {'appid': aid, 'name': _name(aid), 'follow': bool(e.get('follow')), 'state': st,
            'pending': st.startswith('pending'), 'steam_running': running,
            'rev': e.get('rev', rev), 'skipped': skipped,
            'line': _effective(user_profile(raw), prof), 'account': acc, 'at': e.get('at'),
            'eligible': el}


def status_all() -> dict:
    """--steam-base-status all: status(None) plus games: [{appid, name,
    follow, state, own, eligible}] for every installed Steam game, by name.
    own = it has Steam launch options of its own (the user's line wins).
    One read of localconfig.vdf, no per-game parse; eligible is
    eligibility() (not the 'no-block' check, which needs that parse)."""
    from nexus import steamlib
    out = status(None)
    acc = _account()
    raws: dict = {}
    if acc:
        try:
            raws = launch_options_containing(localconfig_path(acc), '')
        except LocalConfigError:
            raws = {}
    games = []
    mapping = _read_compat_mapping()
    for a in steamlib.installed_apps(Path(STEAM_ROOT)):
        aid = str(a['appid'])
        e = out['apps'].get(aid) or {}
        prof = user_profile(raws.get(aid))
        games.append({'appid': aid, 'name': a['name'], 'follow': bool(e.get('follow')),
                      'state': e.get('state') or 'off',
                      'own': bool(prof['env'] or prof['wrappers'] or prof['args']),
                      'eligible': eligibility(aid, a, mapping)})
    out['games'] = games
    return out


def _scan() -> tuple[list[dict], list[tuple[str, str]]]:
    """(hooked_apps(), [(account, why)] for each account whose
    localconfig.vdf Nexus can't read: hooks in it can't be seen)."""
    apps = load_state()['apps']
    out, bad = [], []
    for path in sorted((Path(STEAM_ROOT) / 'userdata').glob('*/config/localconfig.vdf')):
        acc = path.parent.parent.name
        try:
            found = launch_options_containing(path, HOOK_NAME)
        except LocalConfigError as err:
            bad.append((acc, str(err)))
            continue
        for aid, raw in sorted(found.items(), key=lambda kv: int(kv[0]) if _is_id(kv[0]) else 0):
            for hook, a, s, e in token_spans(raw):
                if a != aid:
                    continue
                ent = apps.get(aid) or {}
                out.append({'account': acc, 'appid': aid, 'hook': hook, 'text': raw[s:e],
                            'span': (s, e), 'known': str(ent.get('account')) == acc,
                            'missing': not os.path.isfile(hook)})
    return out, bad


def hooked_apps() -> list[dict]:
    """Every hook token in every account's Steam launch options, whether
    Nexus has a record of it or not: [{account, appid, hook, text, span,
    known, missing}]. text = the token as written in the raw value, at
    span; known = the state has the game on that account; missing = the
    hook file the token runs is gone (Steam can't start the game). Reads
    only; a file without the hook's name costs one read."""
    return _scan()[0]


def doctor_rows(add, group: str) -> None:
    """Doctor: a Steam line whose hook is gone (the game won't start from
    Steam) fails, with Restore (put our hook back) and Remove from Steam; a
    token Nexus has no record of warns, with Remove from Steam; so does an
    account whose launch options Nexus can't read. A dev copy only looks at
    tokens that run its own hook."""
    from nexus import features, platform
    if not features.has('launch_profiles'):
        return
    ours = str(hook_path())
    hooks, bad = _scan()
    for acc, why in bad:
        add(group, 'warn', f"Steam account {acc}: Nexus can't read its launch options",
            why.capitalize() + '.', "Hooks there can't be checked or removed until it reads "
            "again (Steam rewrites the file when it closes)")
    for h in hooks:
        if platform.PROFILE and not _own(h):
            continue                              # the release copy's hook: its own Doctor's
        aid, name = h['appid'], _name(h['appid'])
        remove = {'label': 'Remove from Steam', 'args': ['--steam-base', aid, 'off'],
                  'steam': True}
        if h['missing']:
            restore = h['hook'] == ours
            add(group, 'fail', f"{name}: won't start from Steam",
                f"Its Steam launch options run {h['hook']}, which is gone.",
                ("Restore puts the Nexus hook back; Remove from Steam takes it out of the "
                 "game's launch options" if restore else
                 "Remove from Steam takes it out of the game's launch options"),
                actions=([{'label': 'Restore', 'args': ['--steam-base-flush'],
                           'steam': False}] if restore else []) + [remove])
        elif not h['known']:
            add(group, 'warn', f"{name}: Steam launch options have a Nexus hook Nexus "
                               f"doesn't track",
                f"Steam account {h['account']} runs {h['hook']} for it.",
                "Remove from Steam takes it out, or turn it on again to track it",
                actions=[remove])


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------

def cmd_steam_base(appids: str, value: str, force: bool = False) -> None:
    """--steam-base APPIDS on|off. Refused games are skipped with the reason;
    exit 1 when one failed or none went through."""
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
        print(f"{'' if ok else '[!] '}{_name(aid) if _is_id(aid) else aid}: {msg}.",
              file=sys.stdout if ok else sys.stderr)
    if any(ok is False for _a, ok, _m in results) or \
            (results and not any(ok for _a, ok, _m in results)):
        sys.exit(1)


def cmd_steam_base_status(appid: str | None, as_json: bool = False) -> None:
    if appid and appid.strip().lower() == 'all':
        info = status_all()
        print(json.dumps(info))
        return
    if appid and not _is_id(appid.strip()):
        print("--steam-base-status takes a Steam appid.", file=sys.stderr)
        sys.exit(2)
    info = status(appid or None)
    if as_json:
        print(json.dumps(info))
        return
    if appid:
        print(f"{info['name']}: {info['state']}")
        if not info['eligible']['ok']:
            print(f"  Not offered: {_refusal(info['eligible'])}")
        print(f"  Runs with: {info['line'] or '(no options)'}")
        own = [k for k in info['skipped'] if not k.startswith('flatpak:')]
        flat = [k.split(':', 1)[1] for k in info['skipped'] if k.startswith('flatpak:')]
        if own:
            print(f"  Its own Steam options win over: {', '.join(own)}")
        if flat:
            print(f"  Flatpak Steam can't run: {', '.join(flat)}")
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
