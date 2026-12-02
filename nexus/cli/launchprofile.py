"""Per-game launch profiles and performance presets."""

import json
import os
import re
import shlex
import shutil
import subprocess
from pathlib import Path

from .common import _cached_read, _load_toml, atomic_write, backup_file


#
# Stored in games.json as entry['launch']:
#   {"proton": str|None,          # per-game Proton build (overrides config)
#    "env": [[KEY, VALUE], ...],  # environment variables
#    "wrappers": [argv...],       # wrapper programs before the game, flat argv
#                                 #   e.g. ["gamescope","-W","1920","--","mangohud"]
#    "args": [argv...],           # arguments after the game exe
#    "source": "manual"|"protongen", "updated_at": iso8601}
# An entry without 'launch' has no profile: Steam launch options and Heroic
# env/wrappers are then left exactly as the user set them. A present-but-empty
# profile actively clears them.

PROTONGEN_STATE = Path.home() / ".config/protongen/state.toml"
PROTONGEN_CODE_PREFIX = "protongen:v1:"

# Wrapper programs a flat wrapper argv is split on (for Heroic's per-wrapper
# list), with protongen's outer->inner rank; the names the launchers own and
# the env vars a shared preset may not set. Shared with the GUI (launchedit).
from nexus.launchedit import (DEFAULT_WRAPPER_RANK as _DEFAULT_WRAPPER_RANK,  # noqa: E402
    ENV_KEY_RE as _ENV_KEY_RE, field_diff, frame_limit, frame_limit_env, place_items,
    place_wrapper, RESERVED_ENV as _RESERVED_ENV,
    UNSAFE_ENV_RE as _UNSAFE_ENV_RE, WRAPPER_RANK)


class LaunchParseError(ValueError):
    pass


def _is_env_token(tok: str) -> bool:
    k, sep, _ = tok.partition('=')
    return bool(sep) and bool(_ENV_KEY_RE.match(k))


def empty_profile() -> dict:
    return {'proton': None, 'env': [], 'wrappers': [], 'args': []}


def parse_launch_options(text: str) -> dict:
    """Parse a launch line into a profile (env/wrappers/args, plus proton when
    the line names one via PROTONPATH). Understands:
      - a Steam launch-options string:  ENV=v ... wrappers %command% args
      - a umu command (protongen's umu mode):  ENV=v ... wrappers umu-run <exe> args
      - bare env assignments / game args with no %command% (Steam semantics:
        leading KEY=value are env, anything else is passed to the game).
    Raises LaunchParseError on unbalanced quotes."""
    try:
        toks = shlex.split(text or '')
    except ValueError as e:
        raise LaunchParseError(f"can't parse launch options: {e}") from None
    prof = empty_profile()
    before, after = toks, []
    if '%command%' in toks:
        i = toks.index('%command%')
        before, after = toks[:i], toks[i + 1:]
    elif any(os.path.basename(t) == 'umu-run' for t in toks):
        i = next(i for i, t in enumerate(toks) if os.path.basename(t) == 'umu-run')
        before, after = toks[:i], toks[i + 2:]   # skip umu-run and its exe
    else:
        n = 0
        while n < len(toks) and _is_env_token(toks[n]):
            n += 1
        before, after = toks[:n], toks[n:]
    n = 0
    while n < len(before) and _is_env_token(before[n]):
        n += 1
    for tok in before[:n]:
        k, _, v = tok.partition('=')
        if k == 'PROTONPATH':
            prof['proton'] = os.path.basename(v.rstrip('/')) or None
        elif k in _RESERVED_ENV:
            continue
        else:
            prof['env'] = [e for e in prof['env'] if e[0] != k] + [[k, v]]
    prof['wrappers'] = before[n:]
    prof['args'] = after
    return prof


def profile_is_empty(prof: dict | None) -> bool:
    return not prof or not (prof.get('env') or prof.get('wrappers') or prof.get('args'))


def format_launch_options(prof: dict | None) -> str:
    """The Steam launch-options string for a profile ('' when it sets nothing)."""
    if profile_is_empty(prof):
        return ''
    parts = [f"{k}={shlex.quote(v)}" for k, v in prof.get('env', [])]
    parts += [shlex.quote(t) for t in prof.get('wrappers', [])]
    parts.append('%command%')
    parts += [shlex.quote(t) for t in prof.get('args', [])]
    return ' '.join(parts)


def split_wrappers(wrappers: list[str]) -> list[list[str]]:
    """Split a flat wrapper argv into one argv per program: a new program starts
    at the first token, after a `--`, or at a known wrapper name / absolute path
    to an executable."""
    segs: list[list[str]] = []
    for tok in wrappers:
        starts = (not segs or segs[-1][-1:] == ['--']
                  or os.path.basename(tok) in WRAPPER_RANK
                  or (tok.startswith('/') and os.access(tok, os.X_OK)))
        if starts:
            segs.append([tok])
        else:
            segs[-1].append(tok)
    return segs


# ---------------------------------------------------------------------------
# Performance presets: named switches over a profile's env and wrappers
# ---------------------------------------------------------------------------
#
# Nothing extra is stored: perf_state() reads the switches back out of the
# profile, so hand-written options, protongen presets and these toggles all
# describe one command line.

FPS_ENV = ('DXVK_FRAME_RATE', 'VKD3D_FRAME_RATE')     # D3D8-11 / D3D12 frame caps
PERF_MODES = ('game-performance', 'gamemoderun')     # CachyOS power profile / Feral
UPSCALERS = {'off': [], 'fsr4': [('PROTON_FSR4_UPGRADE', '1')],
             'optiscaler': [('PROTON_USE_OPTISCALER', '1'), ('PROTON_FSR4_UPGRADE', '1')]}
_UPSCALER_KEYS = {'PROTON_FSR4_UPGRADE', 'PROTON_USE_OPTISCALER', 'PROTON_OPTISCALER_CONFIG'}
_GAMESCOPE_RE = re.compile(r'^(\d{3,5})x(\d{3,5})(?:@(\d{2,3}))?$')


def _env_get(prof: dict, key: str) -> str | None:
    return next((v for k, v in prof.get('env', []) if k == key), None)


def _env_set(env: list, key: str, value: str | None) -> list:
    out = [e for e in env if e[0] != key]
    if value is not None:
        out.append([key, value])
    return out


def parse_gamescope(seg: list[str]) -> dict:
    """{w, h, r, render_w, render_h, fsr, fullscreen, hdr} from a gamescope
    wrapper argv (its own options, up to `--`)."""
    g = {'w': None, 'h': None, 'r': None, 'render_w': None, 'render_h': None,
         'fsr': False, 'fullscreen': False, 'hdr': False}
    flags = {'-W': 'w', '--output-width': 'w', '-H': 'h', '--output-height': 'h',
             '-r': 'r', '--nested-refresh': 'r', '-w': 'render_w', '--nested-width': 'render_w',
             '-h': 'render_h', '--nested-height': 'render_h'}
    it = iter(seg[1:])
    for tok in it:
        if tok == '--':
            break
        if tok in flags:
            v = next(it, '')
            g[flags[tok]] = int(v) if v.isdigit() else None
        elif tok in ('-F', '--filter'):
            g['fsr'] = next(it, '') == 'fsr'
        elif tok in ('-U', '--fsr-upscaling'):
            g['fsr'] = True
        elif tok in ('-f', '--fullscreen'):
            g['fullscreen'] = True
        elif tok == '--hdr-enabled':
            g['hdr'] = True
    return g


def gamescope_argv(g: dict) -> list[str]:
    out = ['gamescope']
    for flag, key in (('-W', 'w'), ('-H', 'h'), ('-r', 'r'), ('-w', 'render_w'),
                      ('-h', 'render_h')):
        if g.get(key):
            out += [flag, str(int(g[key]))]
    if g.get('fsr'):
        out += ['-F', 'fsr']
    if g.get('fullscreen'):
        out.append('-f')
    if g.get('hdr'):
        out.append('--hdr-enabled')
    return out + ['--']


def perf_state(prof: dict | None) -> dict:
    prof = prof or {}
    segs = split_wrappers(prof.get('wrappers', []))
    names = [os.path.basename(s[0]) for s in segs]
    up = ('optiscaler' if _env_get(prof, 'PROTON_USE_OPTISCALER') == '1' else
          'fsr4' if _env_get(prof, 'PROTON_FSR4_UPGRADE') == '1' else 'off')
    gs = next((parse_gamescope(s) for s in segs if os.path.basename(s[0]) == 'gamescope'),
              None)
    return {'fps': frame_limit({k: v for k, v in prof.get('env', [])})['fps'],
            'mode': next((m for m in PERF_MODES if m in names), 'off'),
            'mangohud': 'mangohud' in names or _env_get(prof, 'MANGOHUD') == '1',
            'wayland': _env_get(prof, 'PROTON_ENABLE_WAYLAND') == '1',
            'no_hidraw': _env_get(prof, 'PROTON_DISABLE_HIDRAW') == '1',
            'upscaler': up, 'gamescope': gs}


def _rank(seg: list[str]) -> int:
    return WRAPPER_RANK.get(os.path.basename(seg[0]), _DEFAULT_WRAPPER_RANK)


# A wrapper program named bare, as `--try-unset` takes it (no path, no spaces).
_PROGRAM_RE = re.compile(r'^[A-Za-z0-9._+-]+$')


def _check_try_key(key: str) -> None:
    if not _ENV_KEY_RE.match(key):
        raise ValueError(f"'{key}' isn't an environment variable name")
    if key == 'PROTONPATH':
        raise ValueError("PROTONPATH is set by the launcher; use --try-proton BUILD instead")
    if key in _RESERVED_ENV:
        raise ValueError(f"{key} is set by the launcher itself and can't be changed")


def try_profile(prof: dict | None, env=(), unset=(), wrappers=(), place=()) -> dict:
    """A copy of `prof` for one run (`--launch --try-env/--try-unset/
    --try-wrapper/--try-place`), never stored. `env` items are `KEY=VALUE`
    (set or replace), `unset` items are names to drop (an env var, and/or a
    wrapper program by its name), `wrappers` items are one shell-quoted
    program each: it replaces a wrapper of the same program where it stands,
    and a new one goes in protongen's outer-to-inner rank slot, or where
    `place` says (`NAME=WHERE` items or {name: where}: first, last,
    after:NAME). The wrappers already there keep their order. Raises
    ValueError for a malformed item or a name the launcher owns
    (`_RESERVED_ENV`)."""
    argvs = []
    for w in wrappers:
        seg = shlex.split(w)
        if not seg:
            raise ValueError("--try-wrapper got an empty program")
        argvs.append(seg)
    return _vary(prof, env, unset, argvs, place_items(place))


def _vary(prof: dict | None, env, unset, wrappers, place=None) -> dict:
    """try_profile's merge, with each wrapper already one argv and `place`
    a {program: where} dict."""
    place = place or {}
    prof = {**empty_profile(), **(prof or {})}
    out = [list(e) for e in prof.get('env', [])]
    segs = split_wrappers(prof.get('wrappers', []))
    for key in unset:
        if _ENV_KEY_RE.match(key):
            _check_try_key(key)
            out = _env_set(out, key, None)
        elif not _PROGRAM_RE.match(key):
            raise ValueError(f"--try-unset wants a variable or a wrapper program name, got '{key}'")
        # A wrapper program of that name (mangohud, game-performance) goes too.
        segs = [x for x in segs if os.path.basename(x[0]) != key]
    for item in env:
        key, sep, value = item.partition('=')
        if not sep:
            raise ValueError(f"--try-env wants KEY=VALUE, got '{item}'")
        _check_try_key(key)
        out = _env_set(out, key, value)
    for seg in wrappers:
        seg = [str(t) for t in seg]
        if not seg:
            raise ValueError("a wrapper can't be an empty program")
        name = os.path.basename(seg[0])
        if name == 'gamescope' and seg[-1] != '--':
            seg.append('--')                      # gamescope's own options end here
        segs = place_wrapper(segs, seg, place.get(name))
    return {**prof, 'env': out, 'wrappers': [t for x in _settle(segs, place) for t in x],
            'args': list(prof.get('args') or [])}


def _settle(segs: list, place: dict) -> list:
    """`segs` with every `place` entry applied (also to a wrapper already
    there): an `after:X` waits until X (placed itself, or not in yet) is
    where it goes. One whose anchor never comes keeps its rank slot."""
    def names():
        return [os.path.basename(x[0]) for x in segs]
    todo, placed = [n for n in place if n in names()], set()
    while todo:
        left = []
        for name in todo:
            where = place[name]
            anchor = where[6:] if where.startswith('after:') else None
            if anchor and anchor != name and (anchor not in names() or
                                              (anchor in todo and anchor not in placed)):
                left.append(name)
                continue
            segs = place_wrapper(segs, segs[names().index(name)], where)
            placed.add(name)
        if len(left) == len(todo):                  # a missing anchor or a cycle
            break
        todo = left
    return segs


# ---------------------------------------------------------------------------
# The base profile: a game's own changes over the Nexus-owned base (w-181)
# ---------------------------------------------------------------------------
#
# A following game's registry entry carries `launch_base`:
#   {"follow": true, "rev": N, "env": [[K, V]], "unset": [name|program],
#    "wrappers": [[argv]], "args": [argv] (absent = the base's),
#    "fields": {"MANGOHUD_CONFIG": {"position": "top-right", "fps": null}},
#    "place": {"strangle": "first"}}     (a wrapper's slot rank order wouldn't give)
# and its `launch` stays the full effective profile: merge_profile(base, it).

# Variables that hold a list of items; a game's `fields` change single items
# (text before '=' is the item's key, a bare flag is its own key).
COMPOUND_ENV = {'MANGOHUD_CONFIG': ',', 'VKD3D_CONFIG': ','}
_CHANGE_KEYS = ('env', 'unset', 'wrappers', 'args', 'fields', 'place')


def _field_item(key: str, value) -> str:
    return key if value is True or value == '' else f"{key}={value}"


def merge_fields(value: str | None, fields: dict, sep: str = ',') -> str:
    """`value` (a compound variable's items) with `fields` applied: an item
    of the same key is replaced where it stands, None/False drops it, new
    ones go at the end."""
    out, seen = [], set()
    for item in (value or '').split(sep):
        if not item.strip():
            continue
        key = item.partition('=')[0].strip()
        if key not in fields:
            out.append(item)
            continue
        if key in seen:
            continue
        seen.add(key)
        if fields[key] is not None and fields[key] is not False:
            out.append(_field_item(key, fields[key]))
    out += [_field_item(k, v) for k, v in fields.items()
            if k not in seen and v is not None and v is not False]
    return sep.join(out)


def merge_profile(base: dict | None, changes: dict | None) -> dict:
    """The profile a following game runs with: the base with its changes
    merged in like a try run (try_profile), then its args, then `fields`
    per item of a COMPOUND_ENV variable. Raises ValueError for a change the
    launcher owns. The result always has `env`; the base's Proton is kept
    (a game's own pin is put back by the caller)."""
    changes = changes or {}
    place = changes.get('place') if isinstance(changes.get('place'), dict) else {}
    prof = _vary(base, [f"{k}={v}" for k, v in changes.get('env') or []],
                 changes.get('unset') or (), changes.get('wrappers') or (), place)
    if changes.get('args') is not None:
        prof['args'] = [str(a) for a in changes['args']]
    for var, fields in (changes.get('fields') or {}).items():
        if var not in COMPOUND_ENV or not isinstance(fields, dict):
            continue
        cur = _env_get(prof, var)
        value = merge_fields(cur, fields, COMPOUND_ENV[var])
        if not value:
            prof['env'] = _env_set(prof['env'], var, None)
        elif cur is None:
            prof['env'].append([var, value])
        else:                                       # in place: the line reads the same
            prof['env'] = [[k, value if k == var else v] for k, v in prof['env']]
    return prof


def diff_profile(base: dict | None, prof: dict | None) -> dict | None:
    """The changes that turn `base` into `prof` (env compared as a set of
    variables, wrappers and args exactly), or None when no changes can say
    it: hand-ordered wrappers, a variable the launcher owns."""
    base = {**empty_profile(), **(base or {})}
    prof = {**empty_profile(), **(prof or {})}
    be, pe = dict(map(tuple, base['env'])), dict(map(tuple, prof['env']))
    ch: dict = {}
    env = [[k, v] for k, v in pe.items() if be.get(k) != v]
    # A compound variable both have (MANGOHUD_CONFIG): per item, when that
    # says it, so a later base edit to another item still reaches the game.
    fields = {}
    for k, v in list(env):
        if k in COMPOUND_ENV and be.get(k):
            f = field_diff(be[k], v, COMPOUND_ENV[k])
            if merge_fields(be[k], f, COMPOUND_ENV[k]) == v:
                fields[k] = f
                env.remove([k, v])
    unset = [k for k in be if k not in pe]
    bsegs = {os.path.basename(s[0]): s for s in split_wrappers(base['wrappers'])}
    psegs = split_wrappers(prof['wrappers'])
    pnames = {os.path.basename(s[0]) for s in psegs}
    wrappers = [s for s in psegs if bsegs.get(os.path.basename(s[0])) != s]
    unset += [n for n in bsegs if n not in pnames and n not in unset]
    for key, val in (('env', env), ('unset', unset), ('wrappers', wrappers),
                     ('fields', fields)):
        if val:
            ch[key] = val
    if list(prof['args']) != list(base['args']):
        ch['args'] = list(prof['args'])
    try:
        m = merge_profile(base, ch)
        if m['wrappers'] != list(prof['wrappers']) and wrappers:
            # The game's own wrappers where rank order wouldn't put them
            # (Place it): each one's slot, by its neighbour in this line.
            place = {}
            for i, s in enumerate(psegs):
                if s in wrappers:
                    place[os.path.basename(s[0])] = (
                        'first' if i == 0 else 'last' if i == len(psegs) - 1 else
                        f"after:{os.path.basename(psegs[i - 1][0])}")
            ch['place'] = place
            m = merge_profile(base, ch)
    except ValueError:
        return None
    if dict(map(tuple, m['env'])) != pe or m['wrappers'] != list(prof['wrappers']) \
            or m['args'] != list(prof['args']):
        return None
    return ch


def changed_keys(changes: dict | None) -> list[str]:
    """What a game changes over the base, by name: variables, wrapper
    programs, 'args', and a compound variable whose fields it changes."""
    changes = changes or {}
    out: list[str] = []

    def add(k):
        if k not in out:
            out.append(k)
    for k, _v in changes.get('env') or []:
        add(k)
    for k in changes.get('unset') or []:
        add(k)
    for seg in changes.get('wrappers') or []:
        add(os.path.basename(seg[0]))
    if changes.get('args') is not None:
        add('args')
    for var, fields in (changes.get('fields') or {}).items():
        if fields:
            add(var)
    return out


def count_changes(changes: dict | None) -> int:
    """How many changes ("Base + N changes"): each field item and each
    placed wrapper's slot counts."""
    changes = changes or {}
    return (len(changes.get('env') or []) + len(changes.get('unset') or [])
            + len(changes.get('wrappers') or []) + (changes.get('args') is not None)
            + sum(len(f) for f in (changes.get('fields') or {}).values())
            + len(changes.get('place') or {}))


def apply_perf(prof: dict | None, changes: dict) -> dict:
    """A copy of `prof` with the given switches set (keys as perf_state);
    everything else in it is kept. A wrapper turned on goes in protongen's
    outer→inner rank slot; the others keep their order."""
    prof = {**empty_profile(), **(prof or {})}
    env = [list(e) for e in prof.get('env', [])]
    segs = split_wrappers(prof.get('wrappers', []))
    if 'fps' in changes:
        # One limiter: the one frame_limit reports (MangoHud's fps_limit, or
        # the game's own layer); the other goes, so there are never two caps.
        n = int(changes['fps'] or 0)
        cur = {k: v for k, v in env}
        put, drop = frame_limit_env(cur, n, frame_limit(cur)['limiter'] or 'game')
        for k in drop:
            env = _env_set(env, k, None)
        for k, v in put.items():
            if k in {e[0] for e in env}:
                env = [[ek, v if ek == k else ev] for ek, ev in env]      # in place
            else:
                env.append([k, v])
    if 'mode' in changes:
        segs = [s for s in segs if os.path.basename(s[0]) not in PERF_MODES]
        if changes['mode'] in PERF_MODES:
            segs = place_wrapper(segs, [changes['mode']])
    if 'mangohud' in changes:
        env = _env_set(env, 'MANGOHUD', None)
        if changes['mangohud']:
            segs = place_wrapper(segs, ['mangohud'])
        else:
            segs = [s for s in segs if os.path.basename(s[0]) != 'mangohud']
    if 'wayland' in changes:
        env = _env_set(env, 'PROTON_ENABLE_WAYLAND', '1' if changes['wayland'] else None)
    if 'no_hidraw' in changes:
        env = _env_set(env, 'PROTON_DISABLE_HIDRAW', '1' if changes['no_hidraw'] else None)
    if 'upscaler' in changes:
        want = changes['upscaler'] if changes['upscaler'] in UPSCALERS else 'off'
        keep_cfg = _env_get(prof, 'PROTON_OPTISCALER_CONFIG') if want == 'optiscaler' else None
        env = [e for e in env if e[0] not in _UPSCALER_KEYS]
        env += [[k, v] for k, v in UPSCALERS[want]]
        if keep_cfg:
            env.append(['PROTON_OPTISCALER_CONFIG', keep_cfg])
    if 'gamescope' in changes:
        if changes['gamescope']:
            segs = place_wrapper(segs, gamescope_argv(changes['gamescope']))
        else:
            segs = [s for s in segs if os.path.basename(s[0]) != 'gamescope']
    # The wrappers already there keep their order (a placed one too): new
    # ones go in their rank slot.
    prof['env'] = env
    prof['wrappers'] = [t for s in segs for t in s]
    return prof


def parse_perf_args(items: list[str]) -> dict:
    """`fps=60 mode=game-performance mangohud=on wayland=off hidraw=off
    upscaler=fsr4 gamescope=2560x1440@144,fsr,fullscreen,render=1920x1080`
    -> changes for apply_perf. Raises LaunchParseError."""
    on = {'on': True, 'yes': True, 'true': True, '1': True,
          'off': False, 'no': False, 'false': False, '0': False}
    out = {}
    for item in items:
        key, sep, val = item.partition('=')
        key, val = key.strip().lower(), val.strip()
        if not sep:
            raise LaunchParseError(f"expected KEY=VALUE, got {item!r}")
        if key == 'fps':
            if not (val.isdigit() and int(val) <= 1000) and val != 'off':
                raise LaunchParseError("fps= takes a number (0 or off = no cap)")
            out['fps'] = 0 if val == 'off' else int(val)
        elif key == 'mode':
            if val not in (*PERF_MODES, 'off'):
                raise LaunchParseError(f"mode= is one of {', '.join(PERF_MODES)}, off")
            out['mode'] = val
        elif key in ('mangohud', 'wayland', 'hidraw'):
            if val.lower() not in on:
                raise LaunchParseError(f"{key}= is on or off")
            out['no_hidraw' if key == 'hidraw' else key] = \
                (not on[val.lower()]) if key == 'hidraw' else on[val.lower()]
        elif key == 'lsfg':
            if val not in ('off', '2', '3', '4'):
                raise LaunchParseError("lsfg= is off, 2, 3 or 4 (frame multiplier)")
            out['lsfg'] = None if val == 'off' else int(val)
        elif key == 'upscaler':
            if val not in UPSCALERS:
                raise LaunchParseError(f"upscaler= is one of {', '.join(UPSCALERS)}")
            out['upscaler'] = val
        elif key == 'gamescope':
            if val == 'off':
                out['gamescope'] = None
                continue
            parts = [x.strip() for x in val.split(',') if x.strip()]
            m = _GAMESCOPE_RE.match(parts[0]) if parts else None
            if not m:
                raise LaunchParseError("gamescope= starts with WIDTHxHEIGHT[@REFRESH]")
            g = {'w': int(m.group(1)), 'h': int(m.group(2)),
                 'r': int(m.group(3)) if m.group(3) else None}
            for opt in parts[1:]:
                if opt in ('fsr', 'fullscreen', 'hdr'):
                    g[opt] = True
                elif opt.startswith('render='):
                    rm = _GAMESCOPE_RE.match(opt[7:])
                    if not rm or rm.group(3):
                        raise LaunchParseError("render= is WIDTHxHEIGHT")
                    g['render_w'], g['render_h'] = int(rm.group(1)), int(rm.group(2))
                else:
                    raise LaunchParseError(f"unknown gamescope option {opt!r}")
            out['gamescope'] = g
        else:
            raise LaunchParseError(f"unknown setting {key!r} (fps, mode, mangohud, wayland, "
                                   f"hidraw, upscaler, gamescope, lsfg)")
    return out


# lsfg-vk (Lossless Scaling frame generation as a Vulkan layer): one
# [[profile]] per game in its conf.toml, matched on the game's exe name.

LSFG_CONF = Path.home() / '.config/lsfg-vk/conf.toml'
LSFG_LAYER = 'VkLayer_LSFGVK_frame_generation.json'
LSFG_PREFIX = 'Nexus: '


def lsfg_installed() -> bool:
    dirs = [Path.home() / '.local/share/vulkan/implicit_layer.d',
            Path('/usr/share/vulkan/implicit_layer.d'), Path('/etc/vulkan/implicit_layer.d')]
    return any((d / LSFG_LAYER).exists() for d in dirs) and LSFG_CONF.exists()


def _toml_chunks(text: str) -> list[str]:
    """The file split before every table header line ([x] / [[x]]); the
    first chunk holds whatever precedes the first header."""
    chunks, cur = [], []
    for line in text.splitlines(keepends=True):
        if line.lstrip().startswith('[') and cur:
            chunks.append(''.join(cur))
            cur = []
        cur.append(line)
    if cur:
        chunks.append(''.join(cur))
    return chunks


def _lsfg_name(entry: dict) -> str:
    return LSFG_PREFIX + (entry.get('display_name') or entry['slug'])


def lsfg_state(entry: dict) -> dict | None:
    """This game's lsfg-vk profile ({multiplier, flow_scale, performance_mode}),
    {} when it has none, None when lsfg-vk isn't set up."""
    if not lsfg_installed():
        return None
    import tomllib
    try:
        data = tomllib.loads(LSFG_CONF.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None
    name = _lsfg_name(entry)
    hit = next((p for p in data.get('profile', []) if p.get('name') == name), None)
    return ({k: hit.get(k) for k in ('multiplier', 'flow_scale', 'performance_mode')}
            if hit else {})


def lsfg_dll() -> str | None:
    """conf.toml's Lossless.dll path ([global] dll), for lsfg-vk's
    environment mode, which doesn't read conf.toml."""
    import tomllib
    try:
        data = tomllib.loads(LSFG_CONF.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None
    dll = (data.get('global') or {}).get('dll')
    return str(dll) if dll else None


def lsfg_set(entry: dict, multiplier: int | None, flow: float = 1.0,
             performance: bool = False) -> None:
    """Add/replace (multiplier 2–4) or remove (None) this game's profile.
    The rest of the file is kept byte for byte; an unparseable file, or a
    result lsfg-vk-cli rejects, is never left in place."""
    import tomllib
    exe = _entry_paths(entry)[0]
    if multiplier and not exe:
        raise ValueError("the game's exe isn't known (set it in Game settings)")
    text = LSFG_CONF.read_text(encoding='utf-8')
    try:
        data = tomllib.loads(text)
    except ValueError as e:
        raise ValueError(f"{LSFG_CONF} can't be parsed ({e}) — not touching it") from None
    if data.get('version') not in (None, 2):
        raise ValueError(f"lsfg-vk config version {data.get('version')} isn't supported")
    name = _lsfg_name(entry)
    keep = []
    for chunk in _toml_chunks(text):
        if chunk.lstrip().startswith('[[profile]]'):
            try:
                if (tomllib.loads(chunk.replace('[[profile]]', '[p]', 1))
                        .get('p', {}).get('name')) == name:
                    continue
            except ValueError:
                pass
        keep.append(chunk)
    new = ''.join(keep).rstrip('\n') + '\n'
    if multiplier:
        base = next((p for p in data.get('profile', []) if not p.get('active_in')), {})
        q = json.dumps
        block = ["[[profile]]", f"name = {q(name)}", f"active_in = {q(exe.name)}",
                 f"multiplier = {int(multiplier)}", f"flow_scale = {float(flow)!r}",
                 f"performance_mode = {'true' if performance else 'false'}"]
        for k in ('pacing_mode', 'override_present_mode', 'preserve_swapchain_image_count'):
            if k in base:
                v = base[k]
                block.append(f"{k} = {'true' if v is True else 'false' if v is False else q(v)}")
        new = new.rstrip('\n') + '\n\n' + '\n'.join(block) + '\n'
    tomllib.loads(new)                              # never write something unparseable
    backup_file(LSFG_CONF)
    old = text
    atomic_write(LSFG_CONF, new)
    cli = shutil.which('lsfg-vk-cli')
    if cli:
        r = subprocess.run([cli, 'validate', '-c', str(LSFG_CONF)], capture_output=True,
                           text=True, timeout=20)
        if r.returncode != 0:
            atomic_write(LSFG_CONF, old)
            raise ValueError("lsfg-vk-cli rejected the change: "
                             + (r.stderr or r.stdout).strip()[:300])


def heroic_launch_fields(prof: dict) -> dict:
    """The GamesConfig keys a profile owns — the same four protongen's own
    "Apply to Heroic" writes (plus launcherArgs for game arguments). mangohud
    and gamemoderun map to Heroic's native toggles; everything else is a
    wrapperOptions entry."""
    mangohud = gamemode = False
    wrapper_opts = []
    for seg in split_wrappers(prof.get('wrappers', [])):
        name, rest = os.path.basename(seg[0]), seg[1:]
        if name == 'mangohud' and not rest:
            mangohud = True
        elif name == 'gamemoderun' and not rest:
            gamemode = True
        else:
            wrapper_opts.append({'exe': seg[0], 'args': shlex.join(rest)})
    return {
        'enviromentOptions': [{'key': k, 'value': v} for k, v in prof.get('env', [])],
        'wrapperOptions': wrapper_opts,
        'showMangohud': mangohud,
        'useGameMode': gamemode,
        'launcherArgs': shlex.join(prof.get('args', [])),
    }


def profile_from_protongen_config(cfg: dict) -> dict:
    """Convert a protongen Config (state.toml game_memory entry, or a share
    code's `config`) to a profile, emitting wrappers in protongen's own
    outer->inner order so the command matches what protongen shows."""
    prof = empty_profile()
    env: dict[str, str] = {}
    for pair in cfg.get('env') or []:
        if isinstance(pair, (list, tuple)) and len(pair) == 2:
            k, v = str(pair[0]), str(pair[1])
            if _ENV_KEY_RE.match(k) and v != '' and k not in _RESERVED_ENV:
                env[k] = v
    try:
        extra = shlex.split(str(cfg.get('extra_env') or ''))
    except ValueError:
        extra = []
    for tok in extra:
        if _is_env_token(tok):
            k, _, v = tok.partition('=')
            if k not in _RESERVED_ENV:
                env.setdefault(k, v)
    prof['env'] = [[k, v] for k, v in env.items()]
    wr = [(str(p[0]), str(p[1])) for p in (cfg.get('wrappers') or [])
          if isinstance(p, (list, tuple)) and len(p) == 2]
    wr.sort(key=lambda p: WRAPPER_RANK.get(p[0], _DEFAULT_WRAPPER_RANK))
    for key, arg in wr:
        if key == 'gamescope':
            try:
                prof['wrappers'] += ['gamescope', *shlex.split(arg), '--']
            except ValueError:
                prof['wrappers'] += ['gamescope', '--']
        else:
            prof['wrappers'].append(key)
    try:
        prof['args'] = shlex.split(str(cfg.get('game_args') or ''))
    except ValueError:
        prof['args'] = []
    runtime = cfg.get('runtime')
    prof['proton'] = str(runtime) if runtime else None
    return prof


def decode_protongen_code(code: str) -> tuple[str, dict]:
    """Decode a `protongen:v1:<base64 JSON>` preset share code into
    (preset name, profile). Validates like protongen's own decoder."""
    import base64
    text = re.sub(r'\s+', '', code or '')
    if not text.startswith(PROTONGEN_CODE_PREFIX):
        raise LaunchParseError("not a protongen preset code")
    if len(text) > 32 * 1024:
        raise LaunchParseError("preset code is too large")
    try:
        raw = json.loads(base64.b64decode(text[len(PROTONGEN_CODE_PREFIX):],
                                          validate=True).decode('utf-8'))
    except (ValueError, UnicodeDecodeError):
        raise LaunchParseError("preset code is damaged or incomplete") from None
    if not isinstance(raw, dict) or not isinstance(raw.get('config'), dict):
        raise LaunchParseError("preset code has no config in it")
    _check_shared_config(raw['config'])
    name = str(raw.get('name') or 'protongen preset')[:64]
    return name, profile_from_protongen_config(raw['config'])


def _check_shared_config(cfg: dict) -> None:
    """A share code comes from someone else: refuse env vars that can run code
    and wrappers that aren't known launch tools, instead of writing them into
    the game's launcher."""
    keys = [str(p[0]) for p in cfg.get('env') or []
            if isinstance(p, (list, tuple)) and len(p) == 2]
    try:
        keys += [t.partition('=')[0] for t in shlex.split(str(cfg.get('extra_env') or ''))
                 if _is_env_token(t)]
    except ValueError:
        pass
    bad = sorted({k for k in keys if _UNSAFE_ENV_RE.match(k)})
    if bad:
        raise LaunchParseError(f"preset code sets unsafe environment variables: {', '.join(bad)}")
    wrappers = sorted({str(p[0]) for p in cfg.get('wrappers') or []
                       if isinstance(p, (list, tuple)) and len(p) == 2} - set(WRAPPER_RANK))
    if wrappers:
        raise LaunchParseError(f"preset code runs unknown programs: {', '.join(wrappers)}")


def protongen_heroic_id(app_name: str) -> int:
    """protongen's synthetic id for a Heroic game (games.rs heroic_app_id):
    FNV-1a-32 of the app_name with the high bit set."""
    h = 0x811c9dc5
    for b in app_name.encode('utf-8'):
        h ^= b
        h = (h * 0x01000193) & 0xFFFFFFFF
    return h | 0x80000000


def protongen_memory_for(entry: dict) -> tuple[str, dict] | None:
    """protongen's remembered tuning for a managed game, read-only from its
    state.toml: looked up by the Steam shortcut appid first, then by the Heroic
    entry's id. Returns (which, config) or None. Never writes protongen's files
    — it rewrites state.toml wholesale on save."""
    try:
        memory = _cached_read(PROTONGEN_STATE, _load_toml).get('game_memory', {})
    except (OSError, ValueError):
        return None
    ids = []
    if entry.get('steam_appid'):
        ids.append(('Steam', str(int(entry['steam_appid']) & 0xFFFFFFFF)))
    heroic_names = [entry['heroic_app_name']] if entry.get('heroic_app_name') else []
    exe = entry.get('exe') or (str(_entry_paths(entry)[0] or '') or None)
    cfg_dir = find_heroic_config()
    if exe and cfg_dir:
        # A Heroic entry registered before we tracked its app_name.
        lib = _cached_read(_heroic_lib_path(cfg_dir), _load_heroic_library) or {}
        heroic_names += [g['app_name'] for g in lib.get('games', [])
                         if isinstance(g, dict) and g.get('app_name')
                         and _heroic_exe(g) == exe]
    ids += [('Heroic', str(protongen_heroic_id(n))) for n in heroic_names]
    for which, key in ids:
        cfg = memory.get(key)
        if isinstance(cfg, dict):
            return which, cfg
    # Last resort: an entry built in protongen's umu mode for this exact exe.
    for cfg in memory.values():
        if isinstance(cfg, dict) and exe and cfg.get('umu_exe') == exe:
            return 'umu', cfg
    return None


def protongen_default_config() -> dict | None:
    """protongen's default profile (Settings → "Save as default profile",
    `global_profile` in state.toml) — what it offers to apply to any game it
    has no tuning for. Read-only; None when none is saved."""
    try:
        gp = _cached_read(PROTONGEN_STATE, _load_toml).get('global_profile')
    except (OSError, ValueError, ImportError):
        return None
    return gp if isinstance(gp, dict) else None


def protongen_default_profile(entry: dict | None = None) -> dict | None:
    """The default profile as a launch profile for `entry`: its Proton named
    by folder when installed, else the game's current pin is kept."""
    cfg = protongen_default_config()
    if cfg is None:
        return None
    prof = profile_from_protongen_config(cfg)
    hit = proton_by_name(prof.get('proton'))
    prof['proton'] = (hit.parent.name if hit
                      else ((entry or {}).get('launch') or {}).get('proton'))
    return prof


def protongen_bin() -> str | None:
    return shutil.which('protongen') or (
        str(p) if (p := Path.home() / '.local/bin/protongen').exists() else None)


# Siblings, imported last: they import this module too, and every use
# below is inside a function, so the cycle resolves at call time.
from .apply import _entry_paths  # noqa: E402
from .heroic import (_heroic_exe, _heroic_lib_path, _load_heroic_library, find_heroic_config)  # noqa: E402
from .runner import proton_by_name  # noqa: E402
