"""Manage › Launch on the game page (w-183, Option B2): the game's launch
settings as switch tiles in eight groups (nexus/launchtiles.py decides
which, gated by this PC and the game), over the Proton row and Start from,
with suggestions and "Why these?", "+ Add variable or wrapper" (w-185),
the launch line on demand and "Debug in protongen".

Edits wait for the game page's Apply bar. A tile edit is a spec: `--perf`
items for the switches perf already knows, `--keep-try --try-env/--try-unset`
for the rest; Reset to base is `--reset-to-base`. The tiles shown while edits
wait are recomputed here with launchtiles.tiles on a locally edited profile
(no CLI call). The CLI stays the one writer.

Pure helpers first (tile_edit, tile_ops, edited_profile, edited_tiles,
value_text, badge), then the widgets (LaunchTile, CategoryGroup, WhyPopover,
LaunchPanel)."""

import re
import shlex

from PyQt6.QtCore import pyqtSignal, QSize, Qt
from PyQt6.QtGui import QFont
from PyQt6.QtWidgets import (QBoxLayout, QFrame, QGridLayout, QHBoxLayout, QLabel, QLayout,
                             QLineEdit, QPushButton, QToolButton, QVBoxLayout, QWidget)

from nexus import launchtiles
from nexus.launchedit import (frame_limit, frame_limit_env, items as le_items,
    join_items as le_join, LSFG_ENV_KEYS, lsfg_env, lsfg_fields, place_wrapper)
from nexus.launchtiles import POWER_MODES, TILES

from .popover import Popover
from .theme import G, SP, scaled

GS_DEFAULT = '1920x1080@60'           # gamescope's size when its tile is turned on
FPS_DEFAULT = 60
TITLE = "Applying launch settings"
BASE_TITLE = "Saving the base launch profile"
_NAMED = {t[0] for t in TILES}
_VAR_RE = re.compile(r'^[A-Za-z_][A-Za-z0-9_]*$')
_UPSCALER_TEXT = {'fsr4': "FSR 4", 'optiscaler': "OptiScaler", 'xess': "XeSS"}
_GEN_TEXT = {'rdna1': "RDNA 1", 'rdna2': "RDNA 2", 'rdna3': "RDNA 3", 'rdna4': "RDNA 4",
             'gtx': "GTX", 'rtx': "RTX", 'arc': "Arc"}


# ---- pure: edits -> specs -> CLI ops ---------------------------------------

def _env(info: dict) -> dict:
    return {str(k): str(v) for k, v in ((info.get('profile') or {}).get('env') or [])}


def _is_var(key: str) -> bool:
    return key not in _NAMED and key.isupper() and bool(_VAR_RE.match(key))


def gs_spec(g: dict | None, hdr: bool | None = None) -> str | None:
    """--perf's gamescope=… text for a perf_state gamescope dict."""
    if not g or not (g.get('w') and g.get('h')):
        return None
    out = [f"{g['w']}x{g['h']}" + (f"@{g['r']}" if g.get('r') else '')]
    if g.get('fsr'):
        out.append('fsr')
        if g.get('render_w') and g.get('render_h'):
            out.append(f"render={g['render_w']}x{g['render_h']}")
    if g.get('fullscreen'):
        out.append('fullscreen')
    if g.get('hdr') if hdr is None else hdr:
        out.append('hdr')
    return ','.join(out)


def display_spec(info: dict) -> str:
    """gamescope's size for this PC's display mode (info['display'], set by
    the panel from the screen), else GS_DEFAULT."""
    d = info.get('display') or {}
    if d.get('w') and d.get('h'):
        return f"{d['w']}x{d['h']}" + (f"@{d['r']}" if d.get('r') else '')
    return GS_DEFAULT


def framegen_spec(info: dict, fields: dict | None) -> dict:
    """Frame generation through lsfg-vk's environment mode (LSFGVK_ENV=1);
    an old `Nexus:` block in conf.toml goes (--perf lsfg=off) once the tile
    changes. `fields` None turns it off."""
    env = _env(info)
    spec: dict = {'perf': {}, 'env': {}, 'unset': []}
    if fields:
        spec['env'] = lsfg_env(fields.get('multiplier') or 2, fields.get('flow') or 1.0,
                               bool(fields.get('performance')), info.get('lsfg_dll'))
    # Only the variables this page writes: LSFGVK_PACING_MODE and other
    # ones the user added stay.
    spec['unset'] = [k for k in LSFG_ENV_KEYS if k in env and k not in spec['env']]
    if (info.get('lsfg') or {}).get('multiplier'):
        spec['perf']['lsfg'] = 'lsfg=off'
    return spec


def tile_edit(tile: dict, on: bool, info: dict) -> dict:
    """What turning `tile` on or off writes: {'perf': {perf key: item},
    'env': {K: V}, 'unset': [K or program]}."""
    key = tile['key']
    perf = info.get('perf') or {}
    pc = info.get('this_pc') or {}
    tools = pc.get('tools') or {}
    env = _env(info)
    spec: dict = {'perf': {}, 'env': {}, 'unset': []}
    p, e, u = spec['perf'], spec['env'], spec['unset']
    if key == 'framecap':
        p['fps'] = f"fps={(perf.get('fps') or FPS_DEFAULT) if on else 0}"
    elif key == 'power':
        mode = ('game-performance' if tools.get('game-performance') or not
                tools.get('gamemoderun') else 'gamemoderun')
        p['mode'] = f"mode={mode if on else 'off'}"
    elif key == 'mangohud':
        p['mangohud'] = f"mangohud={'on' if on else 'off'}"
    elif key == 'wayland':
        p['wayland'] = f"wayland={'on' if on else 'off'}"
    elif key == 'no_hidraw':
        p['no_hidraw'] = f"hidraw={'off' if on else 'on'}"
    elif key == 'upscaling':
        p['upscaler'] = f"upscaler={('fsr4' if pc.get('fsr4') else 'optiscaler') if on else 'off'}"
        if not on and 'PROTON_XESS_UPGRADE' in env:
            u.append('PROTON_XESS_UPGRADE')
    elif key == 'gamescope':
        spec_ = (gs_spec(perf.get('gamescope')) or display_spec(info)) if on else 'off'
        p['gamescope'] = f"gamescope={spec_}"
    elif key == 'framegen':
        return framegen_spec(info, lsfg_fields(env, info.get('lsfg')) if on else None)
    elif key == 'hdr':
        if on:
            e['DXVK_HDR'] = '1'
        else:
            u += [k for k in ('DXVK_HDR', 'ENABLE_HDR_WSI') if k in env]
            gs = perf.get('gamescope')
            if gs and gs.get('hdr'):
                p['gamescope'] = f"gamescope={gs_spec(gs, hdr=False)}"
    elif key == 'dlss':
        if on:
            e['PROTON_DLSS_UPGRADE'] = '1'
        else:
            u.append('PROTON_DLSS_UPGRADE')
    elif key == 'rt':
        items = [i.strip() for i in env.get('VKD3D_CONFIG', '').split(',') if i.strip()]
        items = [i for i in items if i not in ('dxr', 'dxr11')]
        if on:
            items.append('dxr')
        if items:
            e['VKD3D_CONFIG'] = ','.join(items)
        else:
            u.append('VKD3D_CONFIG')
    elif key == 'ntsync':
        if on:
            u.append('PROTON_NO_NTSYNC')
        else:
            e['PROTON_NO_NTSYNC'] = '1'
    elif key == 'vkbasalt':
        if on:
            e['ENABLE_VKBASALT'] = '1'
        else:
            u.append('ENABLE_VKBASALT')
    elif _is_var(key):
        if on:
            v = tile.get('value')
            e[key] = v if v not in (None, '', '0') else '1'
        else:
            u.append(key)
    elif not on:                       # a wrapper of its own (strangle, prime-run…)
        u.append(key)
    return spec


def _specs(info: dict, edits: dict, extra=()) -> list[dict]:
    tiles = {t['key']: t for c in info.get('tiles') or [] for t in c['tiles']}
    # HDR first: a Gamescope edit of its own wins over HDR's gamescope item.
    order = sorted(edits, key=lambda k: k != 'hdr')
    return [tile_edit(tiles[k], edits[k], info) for k in order if k in tiles] + list(extra)


def _merged(info: dict, edits: dict, extra=()) -> tuple[dict, dict, list, dict, dict]:
    """(perf items, env to set, names to unset, wrappers to add, where each
    added wrapper goes) of every pending edit, later ones winning."""
    perf, env, unset, wrap, place = {}, {}, [], {}, {}
    for s in _specs(info, edits, extra):
        perf.update(s.get('perf') or {})
        for k, v in (s.get('env') or {}).items():
            env[k] = v
            if k in unset:
                unset.remove(k)
        for k in s.get('unset') or ():
            env.pop(k, None)
            wrap.pop(k, None)
            place.pop(k, None)
            if k not in unset:
                unset.append(k)
        for name, argv in (s.get('wrap') or {}).items():
            wrap[name] = list(argv)
            place.pop(name, None)
            if (s.get('place') or {}).get(name):
                place[name] = s['place'][name]
            if name in unset:
                unset.remove(name)
    return perf, env, unset, wrap, place


def _ops(perf_head: list, try_head: list, title: str, info: dict, edits: dict, steam: bool,
         extra=()) -> list[tuple]:
    perf, env, unset, wrap, place = _merged(info, edits, extra)
    ops = []
    if perf:
        ops.append(([*perf_head, *perf.values()], title, steam))
    if env or unset or wrap:
        args = list(try_head)
        for k, v in env.items():
            args += ['--try-env', f"{k}={v}"]
        for k in unset:
            args += ['--try-unset', k]
        for argv in wrap.values():
            args += ['--try-wrapper', shlex.join(argv)]
        for name, where in place.items():
            args += ['--try-place', f"{name}={where}"]
        ops.append((args, title, steam))
    return ops


def tile_ops(slug: str, info: dict, edits: dict, steam: bool, extra=()) -> list[tuple]:
    """The CLI jobs for the pending edits: one --perf, then one --keep-try."""
    return _ops(['--perf', slug], ['--keep-try', slug], TITLE, info, edits, steam, extra)


def base_ops(info: dict, edits: dict, extra=()) -> list[tuple]:
    """The same edits on the base profile (Settings, w-186): one --base-perf,
    then one --base-edit. Steam never holds them up: the base only rebuilds
    the stored profiles; launchers catch up at the next launch or Apply."""
    return _ops(['--base-perf'], ['--base-edit'], BASE_TITLE, info, edits, False, extra)


def count_edits(edits: dict) -> int:
    return len(edits)


def _segments(wrappers) -> list[list[str]]:
    return launchtiles._segments(wrappers)


def _gs_argv(spec: str) -> list[str]:
    parts = spec.split(',')
    out = ['gamescope']
    w, _x, rest = parts[0].partition('x')
    h, _a, r = rest.partition('@')
    out += ['-W', w, '-H', h] + (['-r', r] if r else [])
    for opt in parts[1:]:
        if opt.startswith('render='):
            rw, _x, rh = opt[7:].partition('x')
            out += ['-w', rw, '-h', rh]
        elif opt == 'fsr':
            out += ['-F', 'fsr']
        elif opt == 'fullscreen':
            out.append('-f')
        elif opt == 'hdr':
            out.append('--hdr-enabled')
    return out + ['--']


def edited_profile(info: dict, edits: dict, extra=()) -> dict:
    """The profile as it will be once the edits are applied (a local
    preview of what --perf and --keep-try write: a wrapper turned on goes
    in its rank slot or where Place it says, the others keep their order)."""
    prof = info.get('profile') or {}
    env = dict(_env(info))
    segs = _segments(prof.get('wrappers'))
    lsfg = info.get('lsfg')
    perf, set_env, unset, wrap, place = _merged(info, edits, extra)

    def drop(name):
        nonlocal segs
        segs = [s for s in segs if s[0].rsplit('/', 1)[-1] != name]
    for key, item in perf.items():
        val = item.split('=', 1)[1]
        if key == 'fps':                       # as apply_perf: one limiter, never two caps
            put, gone = frame_limit_env(env, int(val), frame_limit(env)['limiter'] or 'game')
            for k in gone:
                env.pop(k, None)
            env.update(put)
        elif key == 'mode':
            for m in POWER_MODES:
                drop(m)
            if val != 'off':
                segs = place_wrapper(segs, [val])
        elif key == 'mangohud':
            env.pop('MANGOHUD', None)
            if val == 'on':
                segs = place_wrapper(segs, ['mangohud'])
            else:
                drop('mangohud')
        elif key in ('wayland', 'no_hidraw'):
            var = 'PROTON_ENABLE_WAYLAND' if key == 'wayland' else 'PROTON_DISABLE_HIDRAW'
            env.pop(var, None)
            if (val == 'on') == (key == 'wayland'):
                env[var] = '1'
        elif key == 'upscaler':
            cfg = env.get('PROTON_OPTISCALER_CONFIG') if val == 'optiscaler' else None
            for k in ('PROTON_FSR4_UPGRADE', 'PROTON_USE_OPTISCALER', 'PROTON_OPTISCALER_CONFIG'):
                env.pop(k, None)
            if val == 'optiscaler':
                env['PROTON_USE_OPTISCALER'] = '1'
            if val in ('fsr4', 'optiscaler'):
                env['PROTON_FSR4_UPGRADE'] = '1'
            if cfg:
                env['PROTON_OPTISCALER_CONFIG'] = cfg
        elif key == 'gamescope':
            if val != 'off':
                segs = place_wrapper(segs, _gs_argv(val))
            else:
                drop('gamescope')
        elif key == 'lsfg':
            lsfg = None if val == 'off' else {**(lsfg or {}), 'multiplier': int(val)}
    for k in unset:
        env.pop(k, None)
        drop(k)
    env.update(set_env)
    for name, argv in wrap.items():          # as --keep-try: replaced in place, or placed
        segs = place_wrapper(segs, argv, place.get(name))
    return {**prof, 'env': [[k, v] for k, v in env.items()],
            'wrappers': [t for s in segs for t in s], 'lsfg': lsfg}


def edited_tiles(info: dict, edits: dict, extra=(), scope: str = 'game') -> list[dict]:
    """The tiles as they will be: launchtiles.tiles on the edited profile,
    every edited tile owned by the game (by the base, `scope='base'`)."""
    if not edits and not extra:
        return info.get('tiles') or []
    base = info.get('base') or {}
    changes = None
    if scope == 'game' and base.get('state') == 'follow':
        tiles = {t['key']: t for c in info.get('tiles') or [] for t in c['tiles']}
        keys = list(base.get('changes') or [])
        for k in edits:
            keys += (tiles.get(k) or {}).get('keys') or [k]
        _p, env, unset, wrap, _pl = _merged(info, {}, extra)
        keys += [*env, *unset, *wrap]
        for sp in extra:
            for k in sp.get('perf') or {}:
                keys += (tiles.get(launchtiles.PERF_TILE.get(k, k)) or {}).get('keys') or []
        changes = {'unset': keys}
    cats = launchtiles.tiles(info.get('this_pc') or {}, info.get('game_facts'),
                             edited_profile(info, edits, extra), changes, scope)
    # A variable or wrapper tile turned off stays, off, until applied (it
    # isn't in the profile any more, but it's what the user is looking at).
    have = {t['key'] for c in cats for t in c['tiles']}
    for c0 in info.get('tiles') or []:
        cat = next(c for c in cats if c['id'] == c0['id'])
        for t in c0['tiles']:
            k = t['key']
            if k in _NAMED or k in have or edits.get(k) is not False:
                continue
            cat['tiles'].append({**t, 'on': False, 'state': 'shown',
                                 'owner': 'base' if scope == 'base' else 'game',
                                 'reason': None})
            cat['collapsed'] = None
    return cats


def perf_of(prof: dict) -> dict:
    """The bits of perf_state the pages and tile_edit read (frame cap,
    gamescope), for a profile edited here."""
    env = {k: v for k, v in prof.get('env') or []}
    gs = None
    seg = next((s for s in _segments(prof.get('wrappers'))
                if s[0].rsplit('/', 1)[-1] == 'gamescope'), None)
    if seg:
        flags = {'-W': 'w', '-H': 'h', '-r': 'r', '-w': 'render_w', '-h': 'render_h'}
        gs = {'fsr': False, 'fullscreen': False, 'hdr': False}
        it = iter(seg[1:])
        for tok in it:
            if tok == '--':
                break
            if tok in flags:
                v = next(it, '')
                gs[flags[tok]] = int(v) if v.isdigit() else None
            elif tok in ('-F', '--filter'):
                gs['fsr'] = next(it, '') == 'fsr'
            elif tok in ('-f', '--fullscreen'):
                gs['fullscreen'] = True
            elif tok == '--hdr-enabled':
                gs['hdr'] = True
    return {'fps': frame_limit(env)['fps'], 'gamescope': gs}


def partial_base(info: dict, keys) -> dict:
    """`info` with only `keys` (variables, wrapper programs) put back to the
    base's: a pending "Settings from: Base profile"."""
    items_ = [k.partition('.') for k in keys if '.' in k]
    keys = {k for k in keys if '.' not in k}
    base = info.get('base') or {}
    bprof = base.get('profile') or {}
    prof = dict(info.get('profile') or {})
    env = [[k, v] for k, v in prof.get('env') or [] if k not in keys]
    env += [[k, v] for k, v in bprof.get('env') or [] if k in keys]
    benv = {k: v for k, v in bprof.get('env') or []}
    for var, _dot, field in items_:              # one item back to the base's
        bval = dict(le_items(benv.get(var))).get(field)
        for e in env:
            if e[0] == var:
                pairs = [(k, bval if k == field else v) for k, v in le_items(e[1])]
                if field not in {k for k, _v in pairs} and bval is not None:
                    pairs.append((field, bval))
                e[1] = le_join(pairs)
    # As merge_profile saves it: the game's other wrappers keep their order,
    # a reset one comes back after its neighbour in the base line.
    segs = [sg for sg in _segments(prof.get('wrappers')) if sg[0].rsplit('/', 1)[-1] not in keys]
    bsegs = _segments(bprof.get('wrappers'))
    for i, sg in enumerate(bsegs):
        if sg[0].rsplit('/', 1)[-1] in keys:
            segs = place_wrapper(segs, sg, 'first' if i == 0 else
                                 f"after:{bsegs[i - 1][0].rsplit('/', 1)[-1]}")
    prof.update(env=env, wrappers=[t for sg in segs for t in sg])
    left = [k for k in base.get('changes') or [] if k not in keys]
    return {**info, 'profile': prof, 'perf': {**(info.get('perf') or {}), **perf_of(prof)},
            'base': {**base, 'changes': left, 'n_changes': len(left)},
            'tiles': launchtiles.tiles(info.get('this_pc') or {}, info.get('game_facts'),
                                       {**prof, 'lsfg': info.get('lsfg')},
                                       {'unset': left} if base.get('state') == 'follow'
                                       else None, 'game')}


def base_view(info: dict) -> dict:
    """`info` as it will be after Reset to base: the base profile, no
    changes of its own, every set tile the base's."""
    base = info.get('base') or {}
    prof = dict(base.get('profile') or {'env': [], 'wrappers': [], 'args': []})
    return {**info, 'profile': prof, 'perf': perf_of(prof),
            'launch_options': base.get('base_launch_options') or '',
            'base': {**base, 'state': 'follow', 'changes': [], 'n_changes': 0},
            'tiles': launchtiles.tiles(info.get('this_pc') or {}, info.get('game_facts'),
                                       {**prof, 'lsfg': info.get('lsfg')}, {}, 'game')}


# ---- pure: what a tile says --------------------------------------------------

def _cap(s: str) -> str:
    return s[:1].upper() + s[1:]


def _low(s: str) -> str:
    """First letter lower case, unless the word is an acronym (HDR, RDNA)."""
    return s if s[1:2].isupper() else s[:1].lower() + s[1:]


def _mode_text(spec: str) -> str | None:
    """'2560x1440@144' (gamescope's size) as "2560×1440 at 144 Hz"."""
    m = re.match(r'^(\d+)x(\d+)(?:@(\d+))?$', str(spec).split(',', 1)[0])
    if not m:
        return None
    return f"{m.group(1)}×{m.group(2)}" + (f" at {m.group(3)} Hz" if m.group(3) else '')


IDLE_KEYS = ('gamescope', 'vkbasalt', 'framegen', 'power')


def idle_value(tile: dict, info: dict) -> str | None:
    """What an off tile would give if turned on (the value tile_edit
    would write), for "Off · …"; None for a plain switch."""
    key = tile['key']
    if key == 'gamescope':
        return _mode_text(gs_spec((info.get('perf') or {}).get('gamescope'))
                          or display_spec(info))
    if key == 'vkbasalt':
        return "sharpening"                 # vkBasalt's default effect is CAS
    if key == 'framegen':
        return f"{lsfg_fields(_env(info), info.get('lsfg'))['multiplier']}×"
    if key == 'power':
        tools = (info.get('this_pc') or {}).get('tools') or {}
        return ("game-performance" if tools.get('game-performance') or not
                tools.get('gamemoderun') else "GameMode")
    return None


def value_text(tile: dict) -> str:
    """The tile's second line (an off tile with an `idle` value says it:
    "Off · 2560×1440 at 144 Hz")."""
    state, reason = tile.get('state'), tile.get('reason') or {}
    if tile.get('legacy') and state not in ('not_here', 'breaks'):
        return "Not used by Proton 11"            # its "Remove" sits beside it
    if state == 'suggested':
        pc = reason.get('pc') or ''
        return "Suggested · " + (f"game has it, {_low(pc)}" if reason.get('game') else pc)
    if state == 'breaks':
        return "Game won't start"
    if state == 'not_here':
        return _cap(reason.get('pc') or "Not for this PC")
    key, value, on = tile['key'], tile.get('value'), tile.get('on')
    if _is_var(key):
        return f"{key}={value if value is not None else ''}"
    if key == 'ntsync' and on and value == 'default':
        return "On · default"
    if not on:
        return f"Off · {tile['idle']}" if tile.get('idle') else "Off"
    if not value or value == 'on':
        return "On"
    if key == 'framecap':
        return f"{value} fps"
    if key == 'gamescope' and _mode_text(value):
        return _mode_text(value)
    if key == 'upscaling':
        return _UPSCALER_TEXT.get(value, str(value))
    return str(value)


def badge(tile: dict) -> tuple[str, str] | None:
    """(text, kind) of the tile's pill: whose it is, or why it's in trouble."""
    if tile.get('state') == 'breaks':
        return "Not installed", 'danger'
    if tile.get('state') == 'not_here':
        return "Not on this PC", 'warning'
    if tile.get('owner') == 'game':
        return "This game", 'game'
    if tile.get('owner') == 'base':
        return "Base", 'base'
    return None


def gpu_text(pc: dict) -> str:
    vendor = ("AMD" if pc.get('amd') else "NVIDIA" if pc.get('nvidia') else
              "Intel" if pc.get('intel') else "Unknown GPU")
    gen = _GEN_TEXT.get(pc.get('gen') or '')
    return f"{vendor} · {gen}" if gen else vendor


def _yes(v) -> str:
    return "Yes" if v else "Unknown" if v is None else "No"


def suggestion_facts(facts: dict | None, pc: dict) -> str:
    """"Game: ray tracing, HDR · PC: AMD RDNA 4, HDR display, lsfg-vk"."""
    f = facts or {}
    game = [n for k, n in (('rt', "ray tracing"), ('hdr', "HDR"),
                           ('frame_gen', "frame generation")) if f.get(k)]
    game += [u.upper() if len(u) <= 4 else u for u in f.get('upscalers') or []]
    mine = [gpu_text(pc).replace(' · ', ' ')]
    if pc.get('hdr'):
        mine.append("HDR display")
    if (pc.get('tools') or {}).get('lsfg'):
        mine.append("lsfg-vk")
    return " · ".join(x for x in ((f"Game: {', '.join(game)}" if game else ''),
                                  f"PC: {', '.join(mine)}") if x)


_TOOL_NAMES = (('lsfg', "lsfg-vk"), ('gamescope', "gamescope"), ('mangohud', "MangoHud"),
               ('game-performance', "game-performance"), ('gamemoderun', "GameMode"),
               ('vkbasalt', "vkBasalt"))


def pc_line(pc: dict) -> str:
    """The base page's "Detected on this PC" line: "AMD RDNA 4 · HDR display
    · Wayland (niri) · ntsync · lsfg-vk, gamescope, MangoHud"."""
    tools = pc.get('tools') or {}
    session = ("Wayland" if pc.get('wayland') else "X11") + (
        " (niri)" if pc.get('niri') else " (KDE)" if pc.get('kde') else '')
    bits = [gpu_text(pc).replace(' · ', ' '), "HDR display" if pc.get('hdr') else '',
            session, "ntsync" if pc.get('ntsync') else '',
            ", ".join(n for k, n in _TOOL_NAMES if tools.get(k))]
    return " · ".join(b for b in bits if b)


# Under a group on the base page (w-186): what the base can't do there.
def base_group_note(cid: str, pc: dict) -> str:
    if cid == 'upscaling':
        return ("OptiScaler is set per game: it depends on the files in each game's folder."
                + ("" if pc.get('nvidia') else
                   " DLSS upgrade isn't offered: it needs NVIDIA."))
    return {'raytracing': "Only games that have ray tracing get it.",
            'overlays': "Games inherit these MangoHud defaults and can change single fields."
            }.get(cid, '')


BASE_COLLAPSED = {'fixes': "None in the base · fixes are per game",
                  'debug': "Only in protongen"}


# ---- widgets ------------------------------------------------------------------

def _repolish(*ws):
    for w in ws:
        w.style().unpolish(w)
        w.style().polish(w)
        w.update()


def _kicker(text: str) -> QLabel:
    lab = QLabel(text.upper())
    lab.setObjectName("LaunchKicker")
    f = lab.font()
    f.setLetterSpacing(QFont.SpacingType.PercentageSpacing, 106)
    lab.setFont(f)
    return lab


class LaunchTile(QFrame):
    """One setting: name and switch on top, the value (or why it's
    suggested / in trouble) and whose it is below, "›" for its deep-dive.
    The tile is the focus stop (A or a click flips it); "›" is a second
    one. `state` (shown | suggested | not_here | breaks) styles it."""
    toggled = pyqtSignal(str, bool)
    deep = pyqtSignal(str)
    remove = pyqtSignal(str)             # drop the tile's `legacy` variables

    def __init__(self, tile: dict):
        super().__init__()
        self.setObjectName("LaunchTile")
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(SP['3'], SP['2'], SP['3'], SP['2'])
        lay.setSpacing(SP['1'])
        top = QHBoxLayout()
        top.setSpacing(SP['2'])
        self.name = ElideLabel('', "TileName")
        top.addWidget(self.name, 1)
        self.switch = Switch()
        self.switch.setFixedSize(34, 20)
        self.switch.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.switch.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        top.addWidget(self.switch)
        lay.addLayout(top)
        row = QHBoxLayout()
        row.setSpacing(SP['2'])
        self.value = ElideLabel('', "TileValue")
        row.addWidget(self.value, 1)
        self.badge = QLabel()
        self.badge.setObjectName("TileBadge")
        row.addWidget(self.badge)
        self.remove_btn = QPushButton("Remove")
        self.remove_btn.setObjectName("LaunchLink")
        self.remove_btn.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.remove_btn.clicked.connect(self._remove)
        self.remove_btn.nav_jump = self._deep_jump
        row.addWidget(self.remove_btn)
        self.deep_btn = QToolButton()
        self.deep_btn.setObjectName("TileDeep")
        self.deep_btn.setText("›")
        self.deep_btn.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.deep_btn.clicked.connect(self._deep)
        self.deep_btn.nav_jump = self._deep_jump
        row.addWidget(self.deep_btn)
        lay.addLayout(row)
        self.tile: dict = {}
        self.set_tile(tile)

    @property
    def key(self) -> str:
        return self.tile.get('key', '')

    def set_tile(self, tile: dict):
        self.tile = tile
        self.name.setText(tile.get('label') or tile['key'])
        self.switch.setChecked(bool(tile.get('on')))
        self.value.setText(value_text(tile))
        b = badge(tile)
        self.badge.setText(b[0] if b else '')
        self.badge.setProperty('kind', b[1] if b else '')
        self.badge.setVisible(bool(b))
        self.deep_btn.setVisible(bool(tile.get('deep')))
        legacy = tile.get('legacy') or []
        self.remove_btn.setVisible(bool(legacy))
        self.remove_btn.setToolTip(f"Drop {', '.join(legacy)} from the launch line")
        self.deep_btn.setToolTip(f"{tile.get('label')}: more settings")
        state = tile.get('state') or 'shown'
        raw = _is_var(tile['key']) and state == 'shown'
        self.value.setProperty('state', 'raw' if raw else state)
        self.setProperty('state', state)
        self.setToolTip(" · ".join(x for x in ((tile.get('reason') or {}).get('game'),
                                               (tile.get('reason') or {}).get('pc')) if x))
        _repolish(self, self.value, self.badge)

    def toggle(self):
        self.toggled.emit(self.key, not self.tile.get('on'))

    def _deep(self):
        self.deep.emit(self.tile.get('deep') or self.key)

    def _remove(self):
        self.remove.emit(self.key)

    def nav_jump(self, key):
        if key != Qt.Key.Key_Right:
            return None
        return next((b for b in (self.remove_btn, self.deep_btn) if not b.isHidden()), None)

    def _deep_jump(self, key):
        return self if key == Qt.Key.Key_Left else None

    def mouseReleaseEvent(self, ev):
        if ev.button() == Qt.MouseButton.LeftButton \
                and self.rect().contains(ev.position().toPoint()):
            self.toggle()
        super().mouseReleaseEvent(ev)

    def keyPressEvent(self, ev):
        if ev.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            self.toggle()
        else:
            super().keyPressEvent(ev)


class CategoryGroup(QWidget):
    """One of the eight groups: a kicker and two columns of tiles, or one
    folded line (nothing here for this PC, or nothing set or suggested:
    then a click opens it). Tiles are kept by key across refreshes so focus
    stays where it was."""
    toggled = pyqtSignal(str, bool)
    deep = pyqtSignal(str)
    remove = pyqtSignal(str)

    def __init__(self, cid: str, title: str):
        super().__init__()
        self.cid = cid
        self.title = title
        self.opened = False
        self.widgets: dict[str, LaunchTile] = {}
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(SP['1_5'])
        self.head = QWidget()
        hl = QHBoxLayout(self.head)
        hl.setContentsMargins(0, 0, 0, 0)
        hl.setSpacing(SP['2'])
        hl.addWidget(_kicker(title))
        hl.addStretch(1)
        self.hint = QLabel()
        self.hint.setObjectName("LaunchHint")
        hl.addWidget(self.hint)
        lay.addWidget(self.head)
        self.fold = ClickRow()
        self.fold.setObjectName("LaunchFold")
        fl = QHBoxLayout(self.fold)
        fl.setContentsMargins(0, SP['1'], 0, SP['1'])
        fl.setSpacing(SP['2'])
        self.fold_arrow = QLabel("▸")
        self.fold_arrow.setObjectName("LaunchHint")
        fl.addWidget(self.fold_arrow)
        fl.addWidget(_kicker(title))
        self.fold_text = QLabel()
        self.fold_text.setObjectName("LaunchHint")
        # wraps, right-aligned, so a long hint never widens a narrow page (w-275)
        self.fold_text.setWordWrap(True)
        self.fold_text.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        fl.addWidget(self.fold_text, 1)
        for w in self.fold.findChildren(QLabel):
            w.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.fold.clicked.connect(self._open)
        lay.addWidget(self.fold)
        self.grid_host = QWidget()
        self.grid = QGridLayout(self.grid_host)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setSpacing(SP['2'])
        self.grid.setColumnStretch(0, 1)
        self.grid.setColumnStretch(1, 1)
        lay.addWidget(self.grid_host)
        self.note = QLabel()                 # a line under the tiles (the base page's)
        self.note.setObjectName("LaunchHint")
        self.note.setWordWrap(True)
        lay.addWidget(self.note)
        self.note.setVisible(False)

    def set_note(self, text: str):
        self.note.setText(text)
        self.note.setVisible(bool(text) and not self.grid_host.isHidden())

    def _open(self):
        if self.fold.focusPolicy() & Qt.FocusPolicy.TabFocus:
            self.opened = True
            self._show(True)
            first = next((w for w in self.widgets.values() if not w.isHidden()), None)
            if first is not None and self.fold.hasFocus():
                first.setFocus(Qt.FocusReason.OtherFocusReason)

    def _show(self, grid: bool):
        self.head.setVisible(grid)
        self.grid_host.setVisible(grid)
        self.fold.setVisible(not grid)
        self.note.setVisible(grid and bool(self.note.text()))

    def set_tiles(self, cat: dict):
        tiles = [t for t in cat['tiles'] if t['state'] != 'hidden']
        for key in [k for k in self.widgets if k not in {t['key'] for t in tiles}]:
            w = self.widgets.pop(key)
            self.grid.removeWidget(w)
            w.hide()
            w.deleteLater()
        for w in self.widgets.values():
            self.grid.removeWidget(w)
        for i, t in enumerate(tiles):
            w = self.widgets.get(t['key'])
            if w is None:
                w = LaunchTile(t)
                w.toggled.connect(self.toggled)
                w.deep.connect(self.deep)
                w.remove.connect(self.remove)
                self.widgets[t['key']] = w
            else:
                w.set_tile(t)
            self.grid.addWidget(w, i // 2, i % 2)
            w.show()                       # shown now, not one event-loop pass later (w-57)
        self.hint.setText("from the catalog" if self.cid == 'fixes' and tiles else '')
        if not tiles:
            self.fold_text.setText(cat.get('collapsed') or '')
            self.fold.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            self.fold.setCursor(Qt.CursorShape.ArrowCursor)
            self.fold_arrow.setVisible(False)
            self._show(False)
            return
        quiet = all(t['state'] == 'shown' and not t.get('on') and not t.get('owner')
                    for t in tiles)
        if quiet and not self.opened:
            names = [t['label'] for t in tiles]
            self.fold_text.setText(_cap(", ".join(n if i == 0 else _low(n)
                                                  for i, n in enumerate(names))) + " off")
            self.fold.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
            self.fold.setCursor(Qt.CursorShape.PointingHandCursor)
            self.fold_arrow.setVisible(True)
            self._show(False)
        else:
            self._show(True)


class WhyPopover(Popover):
    """"Why these suggestions": what the game has, what this PC is."""
    this_pc = pyqtSignal()

    def __init__(self, parent: QWidget):
        super().__init__(parent, 520)

    def fill(self, facts: dict | None, pc: dict, base: bool = False):
        """`base`: the base profile's (this PC alone, no game column; the
        This PC card is on the same page)."""
        clear_layout(self.body)
        self.body.setSpacing(SP['3'])
        t = QLabel("Why these suggestions")
        t.setObjectName("WhyTitle")
        self.body.addWidget(t)
        intro = QLabel("A switch is suggested when this PC runs it well; every game that "
                       "follows the base gets it. What this PC can't run is never offered."
                       if base else
                       "A switch is suggested only when this game has the feature and "
                       "this PC can run it. What this PC can't run is never offered.")
        intro.setObjectName("WhyText")
        intro.setWordWrap(True)
        self.body.addWidget(intro)
        f = facts or {}
        tools = pc.get('tools') or {}
        names = {'lsfg': "lsfg-vk", 'gamescope': "gamescope", 'mangohud': "MangoHud",
                 'game-performance': "game-performance", 'gamemoderun': "GameMode",
                 'vkbasalt': "vkBasalt"}
        session = ("Wayland" if pc.get('wayland') else "X11") + (
            " · niri" if pc.get('niri') else " · KDE" if pc.get('kde') else '')
        cols = QHBoxLayout()
        cols.setSpacing(SP['4'])
        game_rows = [("Ray tracing", _yes(f.get('rt'))), ("HDR", _yes(f.get('hdr'))),
                     ("Frame gen", _yes(f.get('frame_gen'))),
                     ("Upscalers", ", ".join(u.upper() if len(u) <= 4 else u
                                             for u in f.get('upscalers') or []) or "None found")]
        pc_rows = [("GPU", gpu_text(pc)), ("Display", "HDR on" if pc.get('hdr') else "No HDR"),
                   ("Session", session),
                   ("Kernel", "ntsync" if pc.get('ntsync') else "No ntsync"),
                   ("Installed", ", ".join(n for k, n in names.items() if tools.get(k))
                    or "None of the launch tools")]
        columns = [("This PC", pc_rows, '')]
        if not base:
            columns.insert(0, ("This game", game_rows, "From PCGamingWiki and the game folder"))
        for title, rows, note in columns:
            col = QVBoxLayout()
            col.setSpacing(SP['1'])
            col.addWidget(_kicker(title))
            for name, val in rows:
                r = QHBoxLayout()
                r.setSpacing(SP['2'])
                n = QLabel(name)
                n.setObjectName("WhyKey")
                n.setFixedWidth(72)
                r.addWidget(n, 0, Qt.AlignmentFlag.AlignTop)
                v = QLabel(val)
                v.setObjectName("WhyValue")
                v.setWordWrap(True)
                r.addWidget(v, 1)
                col.addLayout(r)
            if note:
                lab = QLabel(note)
                lab.setObjectName("WhyKey")
                lab.setWordWrap(True)
                col.addWidget(lab)
            col.addStretch(1)
            cols.addLayout(col, 1)
        self.body.addLayout(cols)
        if base:
            return
        foot = QHBoxLayout()
        foot.setSpacing(SP['2'])
        q = QLabel("Detected something wrong?")
        q.setObjectName("WhyKey")
        foot.addWidget(q)
        link = QPushButton("Settings › Playing › This PC")
        link.setObjectName("LaunchLink")
        link.clicked.connect(self._this_pc)
        foot.addWidget(link)
        foot.addStretch(1)
        self.body.addLayout(foot)

    def _this_pc(self):
        self.close_popover()
        self.this_pc.emit()


class SplitRow(QWidget):
    """Two halves on one line, or the right one under the left when the
    line doesn't fit (w-275: a narrow niri tile leaves the game page at
    420 px, and the page can't scroll sideways). Fill `left` and `right`.
    The row's minimum is its wider half's (minimumSizeHint, with the
    layout's own constraint off), so it never widens the page; the
    choice compares the row's own width with the width both halves want,
    which doesn't depend on the choice, so it can't flip back and forth
    (Pitfalls - Qt and PyQt, w-101). Used for Proton / Start from and the
    footer's buttons."""

    PROTON_W = 230                          # the Proton list's width when there is room

    def __init__(self, parent=None):
        super().__init__(parent)
        self.lay = QBoxLayout(QBoxLayout.Direction.LeftToRight, self)
        self.lay.setContentsMargins(0, 0, 0, 0)
        self.lay.setSpacing(SP['2'])
        # the minimum is minimumSizeHint's (the wider half), not the
        # side-by-side sum a box layout would hold the row at
        self.lay.setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)
        halves = []
        for _ in range(2):
            w = QWidget(self)
            h = QHBoxLayout(w)
            h.setContentsMargins(0, 0, 0, 0)
            h.setSpacing(SP['2'])
            halves.append((w, h))
        (self._l, self.left), (self._r, self.right) = halves
        self._combo = None
        self.lay.addWidget(self._l, 1)
        self.lay.addWidget(self._r)

    def fit_combo(self, combo) -> None:
        """The Proton list shrinks with the row (its names elide) instead of
        holding the row at its longest name."""
        combo.setSizeAdjustPolicy(combo.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        combo.setMinimumContentsLength(8)
        self._combo = combo

    def minimumSizeHint(self) -> QSize:
        h = self.lay.minimumSize().height()
        return QSize(max(self._l.minimumSizeHint().width(), self._r.minimumSizeHint().width()), h)

    def _wanted(self) -> int:
        """The width of both halves side by side (a fitted list at PROTON_W)."""
        if self._combo is None:
            left = self._l.sizeHint().width()
        else:
            left = self._l.minimumSizeHint().width() + max(
                0, scaled(self.PROTON_W) - self._combo.minimumSizeHint().width())
        return left + self.lay.spacing() + self._r.sizeHint().width()

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        want = (QBoxLayout.Direction.TopToBottom if self.width() < self._wanted()
                else QBoxLayout.Direction.LeftToRight)
        if self.lay.direction() != want:
            self.lay.setDirection(want)

    def stacked(self) -> bool:
        return self.lay.direction() == QBoxLayout.Direction.TopToBottom


class LaunchPanel(QWidget):
    """Manage › Launch for a game Nexus launches (w-183). `set_info` takes
    --show-launch's JSON; tile edits and Reset to base wait for the game
    page's Apply bar (`ops`, `count`, `discard`); `changed` fires on an edit.
    Proton and Start from are here too (cb_proton, seg_via) but their
    pending state stays with the game page, as before.

    `scope='base'` is the same panel on Settings › Playing › Base launch
    profile (w-186): tiles gated by this PC alone, no Proton, Start from or
    following, "Use the suggestions", "Paste a launch line" and the line
    shown; `ops` are --base-perf / --base-edit, which that page sends as
    soon as the edits settle (then `settle`), and a pasted line is --set-base."""

    LABEL_W = 72                # 'Proton' and 'Start from', one column when stacked

    changed = pyqtSignal()
    deep = pyqtSignal(str)               # a tile's "›" (its sub-page is w-184)
    add_wanted = pyqtSignal()            # "+ Add variable or wrapper" (w-185)
    follow_wanted = pyqtSignal()         # "Use my base profile"
    protongen_wanted = pyqtSignal()      # "Debug in protongen"
    this_pc_wanted = pyqtSignal()        # Why these? › Settings › Playing › This PC
    copy_wanted = pyqtSignal(str)
    run_now = pyqtSignal(list, str)      # a job that doesn't wait for Apply (asked first)

    def __init__(self, scope: str = 'game'):
        super().__init__()
        self.scope = scope
        self.slug = ''
        self.info: dict = {}
        self.edits: dict[str, bool] = {}
        self.specs: dict[str, dict] = {}     # sub-page and Add edits, by where they came from
        self.reset = False
        self.reset_keys: list[str] = []      # Reset to base for some names only (MangoHud)
        self.why: WhyPopover | None = None
        self.page = None                     # the open sub-page (w-184 / w-185)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        self.main = QWidget()
        outer.addWidget(self.main)
        lay = QVBoxLayout(self.main)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(SP['3'])

        st = QHBoxLayout()
        st.setSpacing(SP['2'])
        self.state_text = QLabel()
        self.state_text.setObjectName("LaunchState")
        self.state_text.setWordWrap(True)
        st.addWidget(self.state_text, 1)
        self.btn_reset = QPushButton("Reset to base")
        self.btn_reset.setObjectName("LaunchLink")
        self.btn_reset.setToolTip("Drops this game's own changes when you apply")
        self.btn_reset.clicked.connect(self._reset)
        st.addWidget(self.btn_reset)
        self.btn_follow = QPushButton("Use my base profile")
        self.btn_follow.setObjectName("LaunchLink")
        self.btn_follow.setToolTip("Make this game follow your base launch profile")
        self.btn_follow.clicked.connect(self.follow_wanted)
        st.addWidget(self.btn_follow)
        lay.addLayout(st)
        self.stale = QLabel("Your base profile changed: Steam and Heroic get it at the "
                            "next Apply.")
        self.stale.setObjectName("LaunchHint")
        self.stale.setWordWrap(True)
        self.stale.setVisible(False)
        lay.addWidget(self.stale)

        self.proton_row = SplitRow()
        pr = self.proton_row.left
        lab = QLabel("Proton")
        lab.setObjectName("LaunchState")
        lab.setFixedWidth(scaled(self.LABEL_W))
        pr.addWidget(lab)
        self.cb_proton = NoWheelCombo()
        self.cb_proton.setToolTip("The Proton launch.sh, the Steam shortcut and Heroic all use")
        pr.addWidget(self.cb_proton, 1)
        pr = self.proton_row.right
        lab = QLabel("Start from")
        lab.setObjectName("LaunchState")
        lab.setMinimumWidth(scaled(self.LABEL_W))   # stacked, the pill lines up with the list
        pr.addWidget(lab)
        self.seg_via = SegmentedControl('pill', 30)
        self.seg_via.add('nexus', "Nexus", tip="Play starts the game from Nexus: Discord "
                         "status, stay-awake and session tuning run")
        self.seg_via.add('steam', "Steam", tip="Play starts the game's Steam shortcut: Steam "
                         "Input, the overlay, recording and your Steam status")
        self.seg_via.set_current('nexus', animate=False)
        pr.addWidget(self.seg_via)
        pr.addStretch(1)
        self.proton_row.fit_combo(self.cb_proton)
        lay.addWidget(self.proton_row)

        self.sugg = QFrame()
        self.sugg.setObjectName("SuggestStrip")
        sl = QVBoxLayout(self.sugg)
        sl.setContentsMargins(SP['3'], SP['2'], SP['3'], SP['2'])
        sl.setSpacing(SP['1'])
        srow = QHBoxLayout()
        self.sugg_title = QLabel()
        self.sugg_title.setObjectName("SuggestTitle")
        self.sugg_title.setWordWrap(True)
        srow.addWidget(self.sugg_title, 1)
        self.btn_why = QPushButton("Why these?")
        self.btn_why.setObjectName("LaunchLinkStrong")
        self.btn_why.clicked.connect(self._why)
        self.btn_use_sugg = QPushButton("Use the suggestions")
        self.btn_use_sugg.setObjectName("Primary")
        self.btn_use_sugg.clicked.connect(self.use_suggestions)
        self.sugg_facts = QLabel()
        self.sugg_facts.setObjectName("LaunchHint")
        self.sugg_facts.setWordWrap(True)
        if scope == 'base':                  # facts under the title, the actions beside
            texts = QVBoxLayout()
            texts.setSpacing(SP['0_5'])
            texts.addWidget(self.sugg_title)
            texts.addWidget(self.sugg_facts)
            srow.removeWidget(self.sugg_title)
            srow.addLayout(texts, 1)
            srow.addWidget(self.btn_why)
            srow.addWidget(self.btn_use_sugg)
            sl.addLayout(srow)
        else:
            srow.addWidget(self.btn_why)
            sl.addLayout(srow)
            sl.addWidget(self.sugg_facts)
            self.btn_use_sugg.setParent(self.sugg)
            self.btn_use_sugg.hide()
        self.sugg.setVisible(False)
        lay.addWidget(self.sugg)

        self.groups: list[CategoryGroup] = []
        for cid, title in launchtiles.CATEGORIES:
            g = CategoryGroup(cid, title)
            g.toggled.connect(self._toggled)
            g.deep.connect(self.open_deep)
            g.remove.connect(self.remove_legacy)
            self.groups.append(g)
            lay.addWidget(g)

        self.foot = SplitRow()
        foot = self.foot.left
        self.btn_add = QPushButton("+ Add variable or wrapper")
        self.btn_add.setObjectName("LaunchOutline")
        self.btn_add.clicked.connect(self.open_add)
        foot.addWidget(self.btn_add)
        self.base_pill = QLabel("Base")
        self.base_pill.setObjectName("TileBadge")
        self.base_pill.setProperty('kind', 'base')
        foot.addWidget(self.base_pill)
        self.btn_paste = QPushButton("Paste a launch line")
        self.btn_paste.setObjectName("LaunchOutline")
        self.btn_paste.setToolTip("Replaces the base profile with a whole launch line or a "
                                  "protongen:v1 code")
        self.btn_paste.clicked.connect(self._paste)
        foot.addWidget(self.btn_paste)
        foot.addStretch(1)
        foot = self.foot.right
        self.btn_line = QPushButton("▸ Show the launch line")
        self.btn_line.setObjectName("LaunchLinkMuted")
        self.btn_line.clicked.connect(self._toggle_line)
        foot.addWidget(self.btn_line)
        dot = self.dot = QLabel("·")
        dot.setObjectName("LaunchHint")
        foot.addWidget(dot)
        self.btn_debug = QPushButton("Debug in protongen")
        self.btn_debug.setObjectName("LaunchOutline")
        self.btn_debug.setToolTip("Proton log, Wine trace and verbose DXVK / VKD3D live in "
                                  "protongen")
        self.btn_debug.clicked.connect(self.protongen_wanted)
        foot.addWidget(self.btn_debug)
        foot.addStretch(1)
        lay.addWidget(self.foot)

        self.line_box = QWidget()
        ll = QHBoxLayout(self.line_box)
        ll.setContentsMargins(0, 0, 0, 0)
        self.line_view = QLineEdit()
        self.line_view.setReadOnly(True)
        self.line_view.setObjectName("LaunchLine")
        ll.addWidget(self.line_view, 1)
        self.btn_copy_opts = icon_button(G['copy'], "Copy the launch line", 30, "Ghost")
        self.btn_copy_opts.clicked.connect(self._copy_line)
        ll.addWidget(self.btn_copy_opts)
        self.line_box.setVisible(False)
        lay.addWidget(self.line_box)
        if scope == 'base':
            for w in (self.state_text, self.btn_reset, self.btn_follow, self.stale,
                      self.proton_row, self.btn_debug, self.dot):
                w.setVisible(False)
            self.line_box.setVisible(True)          # the board shows the line open
            self.btn_line.setText("▾ Hide the launch line")
        else:
            self.base_pill.setVisible(False)
            self.btn_paste.setVisible(False)

    # ---- data ----
    def set_info(self, slug: str, info: dict, keep_edits: bool = False):
        if slug != self.slug or not keep_edits:
            self.edits, self.specs, self.reset, self.reset_keys = {}, {}, False, []
        if slug != self.slug:
            for g in self.groups:
                g.opened = False
            self.pop(refocus=False)
        info = dict(info or {})
        info.setdefault('display', screen_mode())
        self.slug, self.info = slug, info
        self._refresh()
        if self.page is not None:
            self.page.fill()

    def tile(self, key: str) -> LaunchTile | None:
        return next((g.widgets[key] for g in self.groups if key in g.widgets), None)

    def _refresh(self):
        if self.scope == 'base':
            self._refresh_base()
            return
        info = self.info
        base = info.get('base') or {}
        state, n = base.get('state'), int(base.get('n_changes') or 0)
        if self.reset:
            self.state_text.setText("Back to your base profile when you apply")
        elif state == 'follow':
            self.state_text.setText("Starts from your base profile"
                                    + (f" · {n} change{'s' * (n != 1)}" if n else ''))
        elif state == 'own':
            self.state_text.setText("Uses its own launch options, not your base profile")
        else:
            self.state_text.setText("Not managed yet: Steam and Heroic keep their own "
                                    "options until you apply some here.")
        self.btn_reset.setVisible(state == 'follow' and n > 0 and not self.reset)
        self.btn_follow.setVisible(state in ('own', 'plain'))
        self.stale.setVisible(bool(base.get('stale')))
        cats = self._cats()
        for g, cat in zip(self.groups, cats):
            g.set_tiles(cat)
        n_sugg = sum(t['state'] == 'suggested' for c in cats for t in c['tiles'])
        self.sugg.setVisible(bool(n_sugg))
        self.sugg_title.setText(f"{n_sugg} suggestion{'s' * (n_sugg != 1)} for this game "
                                f"on this PC")
        self.sugg_facts.setText(suggestion_facts(info.get('game_facts'),
                                                 info.get('this_pc') or {}))
        self.line_view.setText(format_line(self.current_profile()) if self.count() else
                               self.view().get('launch_options') or '')
        self.line_view.setCursorPosition(0)

    def _refresh_base(self):
        pc = self.info.get('this_pc') or {}
        cats = self._cats()
        for g, cat in zip(self.groups, cats):
            if g.cid in BASE_COLLAPSED and cat.get('collapsed'):
                cat = {**cat, 'collapsed': BASE_COLLAPSED[g.cid]}
            g.set_tiles(cat)
            g.set_note(base_group_note(g.cid, pc))
        n_sugg = sum(t['state'] == 'suggested' for c in cats for t in c['tiles'])
        self.sugg.setVisible(True)
        self.sugg_title.setText("Detected on this PC: " + (
            f"{n_sugg} suggestion{'s' * (n_sugg != 1)}" if n_sugg else "nothing to suggest"))
        self.btn_use_sugg.setVisible(bool(n_sugg))
        self.sugg_facts.setText(pc_line(pc))
        self.line_view.setText(format_line(self.current_profile()) if self.count() else
                               self.view().get('launch_options') or '')
        self.line_view.setCursorPosition(0)

    def _cats(self) -> list[dict]:
        view = self.view()
        cats = edited_tiles(view, self.edits, list(self.specs.values()), self.scope)
        # Off tiles say what they'd give (copies: the info's own tiles stay).
        return [{**c, 'tiles': [{**t, 'idle': idle_value(t, view)}
                                if not t.get('on') and t['key'] in IDLE_KEYS else t
                                for t in c['tiles']]} for c in cats]

    def view(self) -> dict:
        """The game's launch info the edits apply to: the base's while a
        Reset to base waits."""
        if self.reset:
            return base_view(self.info)
        return partial_base(self.info, self.reset_keys) if self.reset_keys else self.info

    def current_profile(self) -> dict:
        """The profile as it will be once everything pending is applied."""
        return edited_profile(self.view(), self.edits, list(self.specs.values()))

    def current_tile(self, key: str) -> dict | None:
        cats = self._cats()
        return next((t for c in cats for t in c['tiles'] if t['key'] == key), None)

    def summary(self) -> str:
        """The Launch section's header line."""
        base = self.info.get('base') or {}
        n = int(base.get('n_changes') or 0)
        if base.get('state') == 'follow':
            return f"Base + {n} change{'s' * (n != 1)}" if n else "Base"
        return "Own options" if base.get('state') == 'own' else ''

    # ---- edits ----
    def _toggled(self, key: str, on: bool):
        tiles = {t['key']: t for c in self.view().get('tiles') or [] for t in c['tiles']}
        orig = tiles.get(key)
        self.specs.pop(f"deep:{key}", None)      # the switch overrides its page's edit
        if orig is not None and bool(orig.get('on')) == on:
            self.edits.pop(key, None)            # back where it was: no longer a change
        else:
            self.edits[key] = on
        for g in self.groups:                # never fold up under the user's focus
            if key in g.widgets:
                g.opened = True
        self._refresh()
        self.changed.emit()

    def set_tile(self, key: str, on: bool):
        """A sub-page's own switch."""
        self._toggled(key, on)

    def remove_legacy(self, key: str):
        """A tile's "Remove": its old variables go (PROTON_USE_NTSYNC), as an
        edit like any other: only when asked, never by the switch."""
        tile = self.current_tile(key) or {}
        if tile.get('legacy'):
            self.set_spec(f"legacy:{key}", {'unset': list(tile['legacy'])})
            for g in self.groups:
                if key in g.widgets:
                    g.opened = True

    def use_suggestions(self):
        """"Use the suggestions": every suggested tile on, as one edit."""
        keys = [t['key'] for c in self._cats() for t in c['tiles'] if t['state'] == 'suggested']
        if not keys:
            return
        for key in keys:
            self.edits[key] = True
            for g in self.groups:
                if key in g.widgets:
                    g.opened = True
        self._refresh()
        self.changed.emit()

    def settle(self):
        """The base page sent the pending edits: show them as the profile
        until the CLI's answer replaces it (more edits can follow at once)."""
        if not self.count():
            return
        prof = self.current_profile()
        info = dict(self.info)
        info.update(profile=prof, perf=perf_of(prof), launch_options=format_line(prof),
                    tiles=self._cats())
        self.info = info
        self.edits, self.specs, self.reset, self.reset_keys = {}, {}, False, []
        self._refresh()
        if self.page is not None:
            self.page.fill()

    def set_spec(self, key: str, spec: dict | None):
        """A sub-page's (or Add's) edit, waiting for Apply like a switch."""
        tile = key.split(':', 1)[1] if key.startswith('deep:') else None
        if tile:
            self.edits.pop(tile, None)
            for g in self.groups:
                if tile in g.widgets:
                    g.opened = True
        if spec is None:
            self.specs.pop(key, None)
        else:
            self.specs[key] = spec
        self._refresh()
        self.changed.emit()

    def reset_key(self, key: str):
        """Reset one name to the base's (MangoHud's "Settings from: Base")."""
        base = self.info.get('base') or {}
        var, dot, field = key.partition('.')
        known = field in ((base.get('fields') or {}).get(var) or []) if dot else \
            key in (base.get('changes') or [])
        if known and key not in self.reset_keys:
            if not dot:                       # the whole variable covers its fields
                self.reset_keys = [k for k in self.reset_keys if k.partition('.')[0] != key]
            self.reset_keys.append(key)
        self._refresh()
        self.changed.emit()

    def unreset_key(self, key: str):
        if key in self.reset_keys:
            self.reset_keys.remove(key)

    def _reset(self):
        self.reset = True
        self.edits, self.specs, self.reset_keys = {}, {}, []
        self._refresh()
        self.changed.emit()

    def count(self) -> int:
        return (count_edits(self.edits) + len(self.specs) + int(self.reset)
                + int(bool(self.reset_keys)))

    def ops(self, slug: str, steam: bool) -> list[tuple]:
        if self.scope == 'base':
            return base_ops(self.view(), self.edits, list(self.specs.values()))
        out = []
        if self.reset:
            out.append((['--reset-to-base', slug], "Resetting to the base profile", steam))
        elif self.reset_keys:
            out.append((['--reset-to-base', slug, *self.reset_keys],
                        "Resetting to the base profile", steam))
        return out + tile_ops(slug, self.view(), self.edits, steam, list(self.specs.values()))

    def discard(self):
        self.edits, self.specs, self.reset, self.reset_keys = {}, {}, False, []
        self._refresh()
        if self.page is not None:
            self.page.fill()

    def run_line(self, text: str):
        """A whole launch line (or a protongen code, or '' to clear): it
        replaces the options, so it goes now and the pending edits go."""
        self.edits, self.specs, self.reset, self.reset_keys = {}, {}, False, []
        if self.scope == 'base':
            self.run_now.emit(['--set-base', text], BASE_TITLE)
        else:
            self.run_now.emit(['--set-launch', self.slug, text],
                              "Applying launch options" if text else "Clearing launch options")
        self.pop()
        self._refresh()
        self.changed.emit()

    # ---- sub-pages (w-184, w-185) ----
    def open_deep(self, name: str):
        self.deep.emit(name)
        cls = PAGES.get(name)
        if cls is not None:
            self.push(cls(self))

    def _paste(self):
        self.open_add('line')

    def open_add(self, tab: str = 'variable'):
        self.add_wanted.emit()
        self.push(AddPage(self, tab if isinstance(tab, str) else 'variable'))

    def push(self, page):
        if self.page is not None:
            self._drop_page()
        self.page = page
        self.layout().addWidget(page)
        self.main.hide()
        page.show()                       # shown now, focusable at once (w-57)
        page.default_focus().setFocus(Qt.FocusReason.OtherFocusReason)

    def _drop_page(self):
        page, self.page = self.page, None
        self.layout().removeWidget(page)
        page.hide()
        page.deleteLater()

    def pop(self, refocus: bool = True):
        """Back to the tiles; focus goes to the "›" (or + Add) it came from."""
        if self.page is None:
            return
        key = self.page.tile_key
        self._drop_page()
        self.main.show()
        self._refresh()
        if refocus:
            tile = self.tile(key) if key else None
            target = tile.deep_btn if tile is not None and not tile.deep_btn.isHidden() \
                else self.btn_add
            target.setFocus(Qt.FocusReason.OtherFocusReason)

    def back(self) -> bool:
        """B / Escape: close a sub-page first. True when it did."""
        if self.page is None:
            return False
        self.pop()
        return True

    # ---- the rest ----
    def _why(self):
        win = self.window()
        if self.why is None or self.why.parentWidget() is not win:
            self.why = WhyPopover(win)
            self.why.this_pc.connect(self.this_pc_wanted)
        self.why.fill(self.info.get('game_facts'), self.info.get('this_pc') or {},
                      base=self.scope == 'base')
        self.why.toggle(self.btn_why)

    def _toggle_line(self):
        on = self.line_box.isHidden()
        self.line_box.setVisible(on)
        self.btn_line.setText(("▾ Hide" if on else "▸ Show") + " the launch line")

    def _copy_line(self):
        self.copy_wanted.emit(self.line_view.text())


# Siblings, imported last: they import this module too, and every use
# below is inside a function, so the cycle resolves at call time.
from .dash_base import ClickRow  # noqa: E402
from .details import ElideLabel  # noqa: E402
from .settings_controls import Switch  # noqa: E402
from .launchpages import AddPage, format_line, PAGES, screen_mode  # noqa: E402
from .widgets import clear_layout, icon_button, NoWheelCombo, SegmentedControl  # noqa: E402
