"""Launch-profile edits the game page and the CLI share (w-184, w-185):
the names the launcher owns, wrapper ranks, MangoHud's and OptiScaler's
fields, the frame limiter, lsfg-vk's environment mode, and the checks behind
"Add variable or wrapper". Pure but for check_wrapper, which looks the
program up (`which`, or a stat of the path typed).

The CLI (nexus/cli/launchprofile.py) imports its constants from here, so the
GUI never needs nexus.cli."""

import os
import re
import shlex

# Wrapper programs, with protongen's outer->inner rank (params.toml `order`).
WRAPPER_RANK = {
    'gamescope': 0, 'prime-run': 10, 'game-performance': 20, 'gamemoderun': 30,
    'dlss-swapper': 40, 'obs-gamecapture': 45, 'strangle': 45, 'pw-jack': 45,
    'mangohud': 50,
}
DEFAULT_WRAPPER_RANK = 45
PLACE_WHERE = ('first', 'last')            # or 'after:NAME'; none: Nexus order (rank)


def wrapper_rank(seg) -> int:
    return WRAPPER_RANK.get(os.path.basename(str(seg[0])), DEFAULT_WRAPPER_RANK)


def place_wrapper(segs, seg, where: str | None = None) -> list[list[str]]:
    """`segs` (one argv per wrapper program, outer to inner) with `seg` put
    in: where `where` says ('first', 'last', 'after:NAME'), else in its rank
    slot (after the last wrapper of the same or a lower rank, so a list in
    rank order stays sorted). The wrappers already there keep their order;
    one of the same program is replaced where it stands unless `where` moves
    it. A missing anchor or an unknown `where` falls back to the rank slot."""
    name = os.path.basename(str(seg[0]))
    out = [list(s) for s in segs]
    same = next((i for i, s in enumerate(out) if os.path.basename(str(s[0])) == name), None)
    if same is not None and not where:
        out[same] = list(seg)
        return out
    if same is not None:
        del out[same]
    i = None
    if where == 'first':
        i = 0
    elif where == 'last':
        i = len(out)
    elif where and where.startswith('after:'):
        anchor = where[6:]
        i = next((j + 1 for j, s in enumerate(out) if os.path.basename(str(s[0])) == anchor),
                 None)
    if i is None:
        r = wrapper_rank(seg)
        i = max((j + 1 for j, s in enumerate(out) if wrapper_rank(s) <= r), default=0)
    out.insert(i, list(seg))
    return out


def place_items(place) -> dict:
    """{program: where} from a dict or `NAME=WHERE` items (--try-place).
    Raises ValueError for a malformed one."""
    if isinstance(place, dict):
        pairs = list(place.items())
    else:
        pairs = []
        for item in place or ():
            name, eq, where = str(item).partition('=')
            if not eq:
                raise ValueError(f"--try-place wants NAME=WHERE, got '{item}'")
            pairs.append((name, where))
    out = {}
    for name, where in pairs:
        name, where = os.path.basename(str(name).strip()), str(where or '').strip()
        if not name or not (where in PLACE_WHERE or (where.startswith('after:') and where[6:])):
            raise ValueError(f"--try-place: '{name}={where}' isn't first, last or after:NAME")
        out[name] = where
    return out
# Env vars the launchers set themselves; a profile must not override them or
# the game would run against a different prefix / Steam root.
RESERVED_ENV = {'WINEPREFIX', 'STEAM_COMPAT_DATA_PATH',
                'STEAM_COMPAT_CLIENT_INSTALL_PATH', 'PROTONPATH'}
ENV_KEY_RE = re.compile(r'^[A-Za-z_][A-Za-z0-9_]*$')
# Env vars that can make the loader, a shell, Python (Proton and umu-run are
# Python) or GIO run something else.
UNSAFE_ENV_RE = re.compile(r'^(LD_|PYTHON|PERL5|GIO_|DYLD_)|^(BASH_ENV|ENV|BROWSER|PATH|'
                           r'SHELL|IFS|PROMPT_COMMAND|NODE_OPTIONS|RUBYOPT|GCONV_PATH)$')
SHARE_CODE_PREFIX = "protongen:v1:"


# ---- compound variables (MANGOHUD_CONFIG, VKD3D_CONFIG) ---------------------

def items(value: str | None, sep: str = ',') -> list[tuple[str, object]]:
    """[(key, value)] of a compound variable; a bare flag's value is True."""
    out = []
    for item in (value or '').split(sep):
        item = item.strip()
        if not item:
            continue
        k, eq, v = item.partition('=')
        out.append((k.strip(), v if eq else True))
    return out


def join_items(pairs, sep: str = ',') -> str:
    return sep.join(k if v is True else f"{k}={v}" for k, v in pairs
                    if v is not None and v is not False)


def field_diff(old: str | None, new: str | None, sep: str = ',') -> dict:
    """The per-item changes that turn `old` into `new` (None drops an item).
    The caller checks merge_fields(old, diff) == new: item order may not
    survive, and then the whole value must be stored instead."""
    a, b = dict(items(old, sep)), dict(items(new, sep))
    out = {k: v for k, v in b.items() if a.get(k) != v}
    out.update({k: None for k in a if k not in b})
    return out


# ---- MangoHud ------------------------------------------------------------------

# (id, label, preset=N). The numbers and what they show are MangoHud's own
# (0.8.5 MangoHud.conf.example: 1 fps only, 2 horizontal view, 3 extended,
# 4 high detailed information); the ids predate the labels and stay.
MANGO_PRESETS = (('fps_only', "FPS only", '1'), ('compact', "One line", '2'),
                 ('detailed', "Extended", '3'), ('full', "Detailed", '4'),
                 ('custom', "Custom", None))
MANGO_POSITIONS = ('top-left', 'top-center', 'top-right', 'middle-left', 'middle-right',
                   'bottom-left', 'bottom-center', 'bottom-right')
MANGO_STATS = (('fps', "FPS"), ('frame_timing', "Frame time graph"), ('cpu_stats', "CPU load"),
               ('gpu_stats', "GPU load"), ('cpu_temp', "Temperatures"), ('vram', "VRAM"),
               ('ram', "RAM"), ('gpu_power', "Power draw"), ('wine', "Proton version"),
               ('fsr', "Upscaler in use"))
MANGO_KEYS = ('Shift_R+F12', 'Shift_L+F1', 'Shift_R+F11', 'F12')
_MANGO_KNOWN = {'read_cfg', 'preset', 'position', 'toggle_hud', 'autostart_log',
                'fps_limit', 'gpu_temp', *(k for k, _l in MANGO_STATS)}
# The MangoHud page's fields and the MANGOHUD_CONFIG items each one owns:
# its own Reset to base drops these (fps_limit is the Frame cap tile's).
MANGO_FIELD_ITEMS = {
    'preset': ('preset',),
    'position': ('position',),
    'stats': (*(k for k, _l in MANGO_STATS), 'gpu_temp'),
    'toggle_hud': ('toggle_hud',),
    'log': ('autostart_log',),
    'read_cfg': ('read_cfg',),
}


def mango_reset_keys(field: str, mine, pending=()) -> list[str]:
    """The --reset-to-base keys (MANGOHUD_CONFIG.item) for one page field:
    the items of it the game overrides (`mine`, its fields' names) that
    aren't reset already (`pending`). Empty: nothing of the game's to reset."""
    return [f"MANGOHUD_CONFIG.{k}" for k in MANGO_FIELD_ITEMS.get(field, ())
            if k in (mine or ()) and f"MANGOHUD_CONFIG.{k}" not in (pending or ())]


def mangohud_fields(value: str | None) -> dict:
    """MANGOHUD_CONFIG as the MangoHud page's fields: read_cfg, preset key
    (MANGO_PRESETS; 'custom' with stats), position, stats, toggle_hud, log,
    fps_limit, and `extra`: every item the page doesn't show, kept as it is
    (stat flags next to a numbered preset, a lone gpu_temp, preset=7, ...),
    so value -> fields -> value loses nothing."""
    pairs = items(value)
    d = dict(pairs)
    preset = next((k for k, _l, n in MANGO_PRESETS if n and str(d.get('preset')) == n),
                  'custom')
    used = set()

    def take(k, ok=True):
        if ok and k in d:
            used.add(k)
            return d[k]
        return None
    take('read_cfg', d.get('read_cfg') is True)
    if preset != 'custom':
        take('preset')
    position = take('position', isinstance(d.get('position'), str))
    toggle = take('toggle_hud', isinstance(d.get('toggle_hud'), str))
    log = take('autostart_log', str(d.get('autostart_log')) == '1') is not None
    limit = take('fps_limit', d.get('fps_limit') not in (None, True))
    stats = []
    if preset == 'custom':
        stats = [k for k, _l in MANGO_STATS if d.get(k) is True]
        used.update(stats)
        if 'cpu_temp' in stats and d.get('gpu_temp') is True:
            used.add('gpu_temp')
    return {'read_cfg': 'read_cfg' in used, 'preset': preset, 'position': position,
            'stats': stats, 'toggle_hud': toggle, 'log': log,
            'fps_limit': str(limit) if limit is not None else None,
            'extra': [(k, v) for k, v in pairs if k not in used]}


def mangohud_value(f: dict) -> str:
    """The MANGOHUD_CONFIG value for the page's fields; read_cfg always
    first, so the user's MangoHud.conf is read and these go on top."""
    out: list = []
    if f.get('read_cfg'):
        out.append(('read_cfg', True))
    num = next((n for k, _l, n in MANGO_PRESETS if k == f.get('preset')), None)
    if num:
        out.append(('preset', num))
    if f.get('position'):
        out.append(('position', f['position']))
    if not num:
        out += [(k, True) for k, _l in MANGO_STATS if k in (f.get('stats') or ())]
        if 'cpu_temp' in (f.get('stats') or ()) and \
                'gpu_temp' not in {k for k, _v in f.get('extra') or ()}:
            out.append(('gpu_temp', True))
    if f.get('toggle_hud'):
        out.append(('toggle_hud', f['toggle_hud']))
    if f.get('log'):
        out.append(('autostart_log', '1'))
    if f.get('fps_limit'):
        out.append(('fps_limit', str(f['fps_limit'])))
    out += list(f.get('extra') or ())
    return join_items(out)


# ---- the frame limiter -----------------------------------------------------------

FPS_ENV = ('DXVK_FRAME_RATE', 'VKD3D_FRAME_RATE')


def frame_limit(env: dict) -> dict:
    """{'fps': n, 'limiter': 'game'|'mangohud'|None}: one number, one
    limiter: the game's own layer (DXVK/VKD3D) or MangoHud's fps_limit."""
    for k in FPS_ENV:
        v = env.get(k) or ''
        if v.isdigit() and int(v) > 0:
            return {'fps': int(v), 'limiter': 'game'}
    v = str(dict(items(env.get('MANGOHUD_CONFIG'))).get('fps_limit') or '')
    v = v.split('+')[0]
    if v.isdigit() and int(v) > 0:
        return {'fps': int(v), 'limiter': 'mangohud'}
    return {'fps': 0, 'limiter': None}


def frame_limit_env(env: dict, fps: int, limiter: str = 'game') -> tuple[dict, list]:
    """(env to set, names to unset) for one limiter at `fps` (0: no cap);
    the other limiter is dropped."""
    put, drop = {}, []
    mango = dict(items(env.get('MANGOHUD_CONFIG')))
    use_mango = fps and limiter == 'mangohud'
    for k in FPS_ENV:
        if fps and not use_mango:
            put[k] = str(fps)
        elif k in env:
            drop.append(k)
    if use_mango or 'fps_limit' in mango:
        pairs = [(k, v) for k, v in items(env.get('MANGOHUD_CONFIG')) if k != 'fps_limit']
        if 'MANGOHUD_CONFIG' not in env:
            pairs.insert(0, ('read_cfg', True))      # the user's MangoHud.conf, then this
        if use_mango:
            pairs.append(('fps_limit', str(fps)))
        value = join_items(pairs)
        if value:
            put['MANGOHUD_CONFIG'] = value
        else:
            drop.append('MANGOHUD_CONFIG')
    return put, drop


# ---- OptiScaler (environment only; never OptiScaler.ini) ------------------------

OPTI_NAMES = ('dxgi.dll', 'd3d12.dll', 'dbghelp.dll')
OPTI_ASKS = (('dlss', "DLSS"), ('fsr', "FSR 3.1"), ('xess', "XeSS"))
OPTI_USES = (('fsr4', "FSR 4"), ('fsr31', "FSR 3.1"), ('xess', "XeSS 2"))
OPTI_KEYS = (('', "Insert"), ('0x24', "Home"), ('0x23', "End"), ('0xBF', "/"))
OPTI_ENV_KEYS = ('PROTON_USE_OPTISCALER', 'PROTON_OPTISCALER_NAME',
                 'PROTON_OPTISCALER_CONFIG')
# OptiScaler's own frame generation ([FrameGen] Enabled in OptiScaler 0.9.4's
# ini: true / false / auto). That proton-cachyos passes it through from
# PROTON_OPTISCALER_CONFIG like the other Section.key items is unverified
# (proton-cachyos isn't installed here to check).
OPTI_FG = (('false', "Off"), ('true', "On"), ('auto', "Auto"))
_OPTI_OWN = {'Upscalers.Dx12Upscaler', 'FSR.Fsr4Update', 'Spoofing.Dxgi', 'Menu.ShortcutKey',
             'FrameGen.Enabled'}


def optiscaler_fields(env: dict) -> dict:
    """The Upscaling page's OptiScaler fields from the environment (`fg`:
    OPTI_FG's key, 'auto' when the config doesn't say)."""
    cfg = dict(items(env.get('PROTON_OPTISCALER_CONFIG'), ';'))
    up = str(cfg.get('Upscalers.Dx12Upscaler') or 'fsr31')
    use = 'fsr4' if up == 'fsr31' and str(cfg.get('FSR.Fsr4Update')) == 'true' else \
        up if up in ('fsr31', 'xess') else 'fsr4'
    return {'asks': 'dlss' if str(cfg.get('Spoofing.Dxgi')) == 'true' else 'fsr',
            'use': use, 'key': str(cfg.get('Menu.ShortcutKey') or ''),
            'name': env.get('PROTON_OPTISCALER_NAME') or 'dxgi.dll',
            'fg': str(cfg.get('FrameGen.Enabled') or 'auto'),      # no key: OptiScaler's auto
            'extra': ';'.join(f"{k}={v}" for k, v in
                              items(env.get('PROTON_OPTISCALER_CONFIG'), ';')
                              if k not in _OPTI_OWN)}


def optiscaler_env(f: dict) -> dict:
    """{PROTON_USE_OPTISCALER, PROTON_OPTISCALER_NAME?, PROTON_OPTISCALER_CONFIG}:
    proton-cachyos writes OptiScaler.ini from these at launch."""
    cfg = [('Upscalers.Dx12Upscaler', 'xess' if f.get('use') == 'xess' else 'fsr31')]
    if f.get('use', 'fsr4') == 'fsr4':
        cfg.append(('FSR.Fsr4Update', 'true'))
    if f.get('asks') == 'dlss':
        cfg.append(('Spoofing.Dxgi', 'true'))
    if f.get('key'):
        cfg.append(('Menu.ShortcutKey', f['key']))
    if f.get('fg') and f['fg'] != 'auto':        # Auto: no key, OptiScaler's own default
        cfg.append(('FrameGen.Enabled', f['fg']))
    cfg += [(k, v) for k, v in items(f.get('extra'), ';') if k not in _OPTI_OWN and v is not True]
    out = {'PROTON_USE_OPTISCALER': '1', 'PROTON_OPTISCALER_CONFIG': join_items(cfg, ';')}
    if f.get('name') and f['name'] != 'dxgi.dll':
        out['PROTON_OPTISCALER_NAME'] = f['name']
    return out


# ---- lsfg-vk in environment mode -------------------------------------------------

LSFG_ENV_KEYS = ('LSFGVK_ENV', 'LSFGVK_MULTIPLIER', 'LSFGVK_FLOW_SCALE',
                 'LSFGVK_PERFORMANCE_MODE', 'LSFGVK_DLL_PATH')


def lsfg_env(multiplier: int, flow: float = 1.0, performance: bool = False,
             dll: str | None = None) -> dict:
    """lsfg-vk's settings carried by the launch line (LSFGVK_ENV=1), so the
    profile holds them instead of conf.toml; conf.toml's dll path comes too."""
    out = {'LSFGVK_ENV': '1', 'LSFGVK_MULTIPLIER': str(int(multiplier))}
    if float(flow) != 1.0:
        out['LSFGVK_FLOW_SCALE'] = f"{float(flow):g}"
    if performance:
        out['LSFGVK_PERFORMANCE_MODE'] = '1'
    if dll:
        out['LSFGVK_DLL_PATH'] = dll
    return out


def lsfg_fields(env: dict, conf: dict | None = None) -> dict:
    """{multiplier, flow, performance} from the env mode, else conf.toml's block."""
    if env.get('LSFGVK_ENV') == '1' or 'LSFGVK_MULTIPLIER' in env:
        m = env.get('LSFGVK_MULTIPLIER') or '2'
        try:
            flow = float(env.get('LSFGVK_FLOW_SCALE') or 1.0)
        except ValueError:
            flow = 1.0
        return {'multiplier': int(m) if m.isdigit() else 2, 'flow': flow,
                'performance': env.get('LSFGVK_PERFORMANCE_MODE') == '1'}
    c = conf or {}
    return {'multiplier': int(c.get('multiplier') or 2), 'flow': float(c.get('flow_scale') or 1.0),
            'performance': bool(c.get('performance_mode'))}


# ---- Add variable or wrapper: the checks -------------------------------------------

def check_entry(text: str, known: dict | None = None) -> dict:
    """What typing KEY=VALUE would do: {'kind': ok|known|risky|refused, 'key',
    'value', 'tile', 'reason'}. `known` maps catalog keys to {'label', 'tile'}."""
    text = (text or '').strip()
    out = {'kind': 'refused', 'key': '', 'value': '', 'tile': None, 'reason': ''}
    if text.startswith(SHARE_CODE_PREFIX):
        out['reason'] = "A protongen code: paste it under Launch line."
        return out
    key, eq, value = text.partition('=')
    key = key.strip()
    out.update(key=key, value=value)
    if not eq:
        out['reason'] = "Type NAME=value."
    elif not ENV_KEY_RE.match(key):
        out['reason'] = "Use letters, digits and _, not starting with a digit."
    elif key == 'PROTONPATH':
        out['reason'] = "Pick the Proton build in the Proton list."
    elif key in RESERVED_ENV:
        out['reason'] = "Nexus sets this itself for every launch."
    elif UNSAFE_ENV_RE.match(key):
        out.update(kind='risky', reason="Loads another program into the game's launcher. "
                                        "Add it only if you trust it.")
    else:
        hit = (known or {}).get(key)
        if hit and hit.get('tile'):
            out.update(kind='known', tile=hit['tile'],
                       reason=f"Known: {hit.get('label') or key}. Lands on the "
                              f"{hit.get('tile_label') or hit['tile']} tile.")
        else:
            out.update(kind='ok', reason=f"Known: {hit['label']}." if hit else
                       "Not in the catalog; added as typed.")
    return out


_OWN_TILE = {'gamescope': ('gamescope', "Gamescope"), 'mangohud': ('mangohud', "MangoHud")}


def check_wrapper(text: str, pc: dict | None, prof: dict | None, which=None) -> dict:
    """What adding wrapper `text` would do: {'kind': known|own_tile|in_use|
    missing|other|refused, 'argv', 'name', 'rank', 'reason'}. A program Nexus
    doesn't know is resolved to its absolute path (`which`), which also starts
    a new program on the launch line."""
    try:
        argv = shlex.split(text or '')
    except ValueError:
        argv = []
    out = {'kind': 'refused', 'argv': argv, 'name': '', 'rank': DEFAULT_WRAPPER_RANK,
           'reason': "Type a program and its options."}
    if not argv:
        return out
    name = os.path.basename(argv[0])
    tools = (pc or {}).get('tools') or {}
    used = {os.path.basename(t) for t in (prof or {}).get('wrappers') or []}
    out.update(name=name, rank=WRAPPER_RANK.get(name, DEFAULT_WRAPPER_RANK))
    if name in _OWN_TILE:
        out.update(kind='own_tile', reason=f"On its own tile: {_OWN_TILE[name][1]}.")
    elif name in used:
        out.update(kind='in_use', reason="Already in this game's launch.")
    elif name in WRAPPER_RANK:
        if tools.get(name):
            other = {'gamemoderun': 'game-performance', 'game-performance': 'gamemoderun'}
            clash = other.get(name)
            out.update(kind='known', reason=f"Don't stack with {clash}." if clash and clash in used
                       else "Installed.")
        else:
            out.update(kind='missing', reason="Not installed.")
    else:
        if '/' in argv[0] or argv[0].startswith('~'):
            path = os.path.abspath(os.path.expanduser(argv[0]))
            if not (os.path.isfile(path) and os.access(path, os.X_OK)):
                path = None
        else:
            path = which(argv[0]) if which else None
        if not path:
            out.update(kind='missing', reason=f"{argv[0]} isn't installed (not on PATH).")
        else:
            out.update(kind='other', argv=[path, *argv[1:]],
                       reason="Not a wrapper Nexus knows. It runs before the game with "
                              "your rights.")
    return out
