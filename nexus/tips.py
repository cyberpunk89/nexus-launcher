"""Optimisation advice. Two kinds:

- system checks (read-only): things like an inactive sched-ext scheduler, a
  low vm.max_map_count or the power-saver profile. Each suggests a command
  for the user to run; Nexus never changes system settings itself.
- per-game suggestions: protongen's recipe catalog filtered by this machine's
  GPU/features (and ProtonDB tier where known), as launch-option strings."""

import os
import re
try:
    import resource
except ImportError:             # Windows
    resource = None
import shlex
import shutil
import subprocess
import tomllib
from pathlib import Path

from .launchedit import WRAPPER_RANK
from .paths import PROTONGEN_CONFIG

LSFG_CONF = Path.home() / '.config/lsfg-vk/conf.toml'
LSFG_LAYER = 'VkLayer_LSFGVK_frame_generation.json'
BUNDLED_RECIPES = Path(__file__).resolve().parent / 'data' / 'recipes.toml'
PCI_IDS = [Path('/usr/share/hwdata/pci.ids'), Path('/usr/share/misc/pci.ids')]
VENDORS = {'0x1002': 'amd', '0x10de': 'nvidia', '0x8086': 'intel'}

# Recent AMD dGPUs a distro's pci.ids may not know yet: device id -> (name, gen).
AMD_IDS = {
    '0x7550': ('Radeon RX 9070 / 9070 XT', 'rdna4'), '0x7551': ('Radeon AI PRO R9700', 'rdna4'),
    '0x7590': ('Radeon RX 9060 XT', 'rdna4'), '0x7591': ('Radeon RX 9060', 'rdna4'),
    '0x744c': ('Radeon RX 7900 XT / XTX', 'rdna3'), '0x7448': ('Radeon PRO W7900', 'rdna3'),
    '0x747e': ('Radeon RX 7800 XT / 7700 XT', 'rdna3'), '0x7480': ('Radeon RX 7600', 'rdna3'),
    '0x7483': ('Radeon RX 7600M', 'rdna3'), '0x7489': ('Radeon RX 7400 / 7500', 'rdna3'),
}


def _protongen_gpu_gen() -> str | None:
    """The GPU generation the user picked in protongen (it wins there too)."""
    try:
        state = tomllib.loads((PROTONGEN_CONFIG / 'state.toml').read_text(encoding='utf-8'))
        return state.get('gpu_gen') or None
    except (OSError, ValueError):
        return None


# ---- hardware -------------------------------------------------------------

def _pci_name(vendor: str, device: str) -> str | None:
    v, d = vendor.removeprefix('0x').lower(), device.removeprefix('0x').lower()
    for p in PCI_IDS:
        try:
            lines = p.read_text(encoding='utf-8', errors='replace').splitlines()
        except OSError:
            continue
        in_vendor = False
        for line in lines:
            if line.startswith(v + ' '):
                in_vendor = True
            elif in_vendor and line.startswith('\t') and not line.startswith('\t\t'):
                if line[1:5].lower() == d:
                    return line[7:].strip()
            elif in_vendor and line and not line.startswith('\t'):
                break
    return None


def hardware() -> dict:
    """GPUs from /sys/class/drm, plus desktop features recipes can depend on.
    AMD generation (RDNA3/4) comes from the PCI name ("Navi 3x"/"Navi 4x"),
    the same way protongen detects it."""
    gpus, seen = [], set()
    for card in sorted(Path('/sys/class/drm').glob('card[0-9]*')):
        dev = card / 'device'
        try:
            vendor = (dev / 'vendor').read_text(encoding='utf-8').strip()
            device = (dev / 'device').read_text(encoding='utf-8').strip()
            slot = dev.resolve().name
        except OSError:
            continue
        if slot in seen or '-' in card.name:
            continue
        seen.add(slot)
        known = AMD_IDS.get(device.lower()) if VENDORS.get(vendor) == 'amd' else None
        name = _pci_name(vendor, device) or (known and known[0]) or f"{vendor}:{device}"
        gen = known[1] if known else None
        m = re.search(r'Navi\s*(\d)', name)
        if VENDORS.get(vendor) == 'amd' and m and not gen:
            gen = {'3': 'rdna3', '4': 'rdna4', '2': 'rdna2', '1': 'rdna1'}.get(m.group(1))
        bv = dev / 'boot_vga'
        boot = bv.exists() and bv.read_text(encoding='utf-8').strip() == '1'
        gpus.append({'vendor': VENDORS.get(vendor, vendor), 'name': name, 'gen': gen,
                     'slot': slot, 'boot_vga': boot,
                     'integrated': bool(re.search(r'Raphael|Granite Ridge|Phoenix|Rembrandt|'
                                                  r'Renoir|Cezanne|Strix|HD Graphics|UHD|Iris',
                                                  name, re.IGNORECASE))})
    override = _protongen_gpu_gen()
    if override in ('rdna3', 'rdna4'):
        for g in gpus:
            if g['vendor'] == 'amd' and not g['integrated']:
                g['gen'] = override
    desktop = os.environ.get('XDG_CURRENT_DESKTOP', '')
    features = {
        'wayland': bool(os.environ.get('WAYLAND_DISPLAY')),
        'kde': 'KDE' in desktop.upper(),
        'ntsync': Path('/dev/ntsync').exists(),
        'rdna3': any(g['gen'] == 'rdna3' for g in gpus),
        'rdna4': any(g['gen'] == 'rdna4' for g in gpus),
    }
    features['fsr4'] = features['rdna4'] or features['rdna3']
    discrete = [g for g in gpus if not g['integrated']]
    return {'gpus': gpus, 'vendors': sorted({g['vendor'] for g in discrete or gpus}),
            'features': features, 'hybrid': len(gpus) > 1 and bool(discrete)}


# ---- this PC (w-182) -------------------------------------------------------

RT_GENS = ('rdna2', 'rdna3', 'rdna4', 'rtx', 'arc')
GENS = ('rdna1', 'rdna2', 'rdna3', 'rdna4', 'gtx', 'rtx', 'arc')
# What --this-pc-set may correct: on/off facts, and the GPU generation.
PC_FLAGS = ('amd', 'nvidia', 'intel', 'rt', 'hdr', 'wayland', 'niri', 'kde', 'ntsync',
            'fsr4', 'rdna3', 'rdna4', 'hybrid')
PC_KEYS = PC_FLAGS + ('gpu_gen',)
_LAYER_DIRS = ('~/.local/share/vulkan/implicit_layer.d', '/usr/share/vulkan/implicit_layer.d',
               '/etc/vulkan/implicit_layer.d', '~/.local/share/vulkan/explicit_layer.d',
               '/usr/share/vulkan/explicit_layer.d')
_EXTRA_PKGS = {'lsfg': 'lsfg-vk', 'vkbasalt': 'vkbasalt', 'strangle': 'libstrangle',
               'obs-gamecapture': 'obs-vkcapture', 'pw-jack': 'pipewire-jack'}


def _protongen_hdr() -> bool:
    """protongen's "HDR display" switch (its Settings; it can't detect HDR)."""
    try:
        state = tomllib.loads((PROTONGEN_CONFIG / 'state.toml').read_text(encoding='utf-8'))
        return state.get('hdr') is True
    except (OSError, ValueError):
        return False


def _kde_hdr() -> bool:
    """An enabled, connected output with HDR on, from kscreen-doctor -j."""
    import json
    out = _run(['kscreen-doctor', '-j'])
    try:
        outputs = json.loads(out).get('outputs', []) if out else []
    except (ValueError, AttributeError):
        return False
    return any(o.get('enabled') and o.get('connected', True)
               and (o.get('hdr') is True or o.get('hdrEnabled') is True)
               for o in outputs if isinstance(o, dict))


def _gpu_gen(gpu: dict | None) -> str | None:
    if not gpu:
        return None
    if gpu.get('gen'):
        return gpu['gen']
    name = gpu.get('name') or ''
    if gpu.get('vendor') == 'nvidia':
        return 'rtx' if re.search(r'\bRTX\b', name) else 'gtx' if re.search(r'\bGTX\b', name) \
            else None
    if gpu.get('vendor') == 'intel' and re.search(r'\bArc\b', name):
        return 'arc'
    return None


# vkBasalt's implicit layer manifest: upstream's meson installs it as
# vkBasalt.json (layer VK_LAYER_VKBASALT_post_processing, enabled by
# ENABLE_VKBASALT=1). The other names are harmless fallbacks for packagers.
VKBASALT_LAYERS = ('vkBasalt.json', 'vkbasalt.json', 'vkBasalt.x86_64.json')


def _vulkan_layer(*names: str) -> bool:
    return any((Path(d).expanduser() / n).exists() for d in _LAYER_DIRS for n in names)


def this_pc(overrides: dict | None = None, hw: dict | None = None) -> dict:
    """What this PC can run, for gating launch tiles: the GPU (vendor,
    generation, ray tracing), the session (Wayland, niri, KDE), ntsync, an HDR
    display (protongen's switch, else KDE's kscreen-doctor, else no — niri
    can't tell), the launch tools installed and the package for each.
    `overrides` (the base store's `pc`: This PC corrections, None = detected)
    beat detection; `detected` keeps what was found."""
    from nexus.launchtiles import wrapper_pkgs
    hw = hw or hardware()
    feats = hw.get('features') or {}
    discrete = [g for g in hw.get('gpus') or [] if not g.get('integrated')]
    main = (discrete or hw.get('gpus') or [None])[0]
    vendors = set(hw.get('vendors') or ())
    gen = _gpu_gen(main)
    hdr = _protongen_hdr() or (bool(feats.get('kde')) and _kde_hdr())
    det = {'amd': 'amd' in vendors, 'nvidia': 'nvidia' in vendors, 'intel': 'intel' in vendors,
           'gen': gen, 'hdr': bool(hdr), 'wayland': bool(feats.get('wayland')),
           'niri': bool(os.environ.get('NIRI_SOCKET')), 'kde': bool(feats.get('kde')),
           'ntsync': bool(feats.get('ntsync')), 'hybrid': bool(hw.get('hybrid'))}
    ov = {k: v for k, v in (overrides or {}).items() if k in PC_KEYS and v is not None}
    pc = {**det}
    for k in PC_FLAGS:
        if k in ov and k in pc:
            pc[k] = bool(ov[k])
    if ov.get('gpu_gen') in GENS:
        pc['gen'] = ov['gpu_gen']
    pc['rdna3'], pc['rdna4'] = pc['gen'] == 'rdna3', pc['gen'] == 'rdna4'
    pc['fsr4'] = pc['rdna3'] or pc['rdna4']
    pc['rt'] = pc['gen'] in RT_GENS
    for k in ('rdna3', 'rdna4', 'fsr4', 'rt'):
        if k in ov:
            pc[k] = bool(ov[k])
    det.update({'rdna3': det['gen'] == 'rdna3', 'rdna4': det['gen'] == 'rdna4',
                'rt': det['gen'] in RT_GENS})
    det['fsr4'] = det['rdna3'] or det['rdna4']
    pkgs = {**_EXTRA_PKGS, **wrapper_pkgs()}
    names = sorted(set(WRAPPER_RANK) | {n for n in pkgs if n not in _EXTRA_PKGS})
    tools = {n: bool(shutil.which(n)) for n in names}
    tools['lsfg'] = lsfg_installed()
    tools['vkbasalt'] = _vulkan_layer(*VKBASALT_LAYERS)
    return {**pc, 'tools': tools, 'pkg': {n: pkgs[n] for n in tools if n in pkgs},
            'detected': det, 'overrides': ov}


def lsfg_installed() -> bool:
    dirs = [Path.home() / '.local/share/vulkan/implicit_layer.d',
            Path('/usr/share/vulkan/implicit_layer.d'), Path('/etc/vulkan/implicit_layer.d')]
    return any((d / LSFG_LAYER).exists() for d in dirs) and LSFG_CONF.exists()


def scan_game_dlls(folder, max_depth: int = 3, max_entries: int = 20000) -> dict:
    """Upscaler DLLs a game ships, from its folder: {dlss, fsr, xess,
    optiscaler: path|None}. Breadth first, at most `max_depth` folders deep
    and `max_entries` entries in all (a huge folder is just not finished)."""
    pats = (('dlss', re.compile(r'^nvngx_dlss.*\.dll$', re.I)),
            ('fsr', re.compile(r'^amd_fidelityfx_.*\.dll$', re.I)),
            ('xess', re.compile(r'^libxess.*\.dll$', re.I)),
            ('optiscaler', re.compile(r'^optiscaler\.(ini|dll)$', re.I)))
    found = {k: None for k, _p in pats}
    level, seen = [Path(folder)], 0
    for _depth in range(max_depth + 1):
        nxt = []
        for d in level:
            try:
                entries = list(os.scandir(d))
            except OSError:
                continue
            seen += len(entries)
            if seen > max_entries:
                return found
            for e in entries:
                try:
                    if e.is_dir(follow_symlinks=False):
                        nxt.append(Path(e.path))
                        continue
                except OSError:
                    continue
                for k, pat in pats:
                    if found[k] is None and pat.match(e.name):
                        found[k] = e.path
        level = nxt
    return found


# ---- protongen recipes ----------------------------------------------------

def load_recipes() -> tuple[list[dict], str]:
    """protongen's recipes: the user's override if present, else our bundled copy."""
    for p in (PROTONGEN_CONFIG / 'recipes.toml', BUNDLED_RECIPES):
        try:
            return tomllib.loads(p.read_text(encoding='utf-8')).get('recipe', []), str(p)
        except (OSError, ValueError):
            continue
    return [], ''


def recipe_launch_string(r: dict) -> str:
    parts = [f"{k}={shlex.quote(str(v))}" for k, v in r.get('env', [])]
    for w in r.get('wrappers', []):
        cmd, args = (w[0], w[1] if len(w) > 1 else '')
        if cmd == 'gamescope':
            parts += ['gamescope', *shlex.split(args or ''), '--']
        else:
            parts += [cmd, *shlex.split(args or '')]
    parts.append('%command%')
    return ' '.join(parts)


def recipes_for(hw: dict, tier: str | None = None, kinds=('profile', 'fix')) -> list[dict]:
    """Recipes that fit this machine. A recipe restricted to ProtonDB tiers
    only shows when the game's tier is known and listed."""
    recipes, source = load_recipes()
    feats = hw['features']
    out = []
    for r in recipes:
        if r.get('kind', 'profile') not in kinds:
            continue
        gpu = r.get('gpu', 'any')
        if gpu != 'any' and gpu not in hw['vendors']:
            continue
        needs = r.get('needs', [])
        unknown = [n for n in needs if n not in feats]      # e.g. hdr: can't detect
        if any(n in feats and not feats[n] for n in needs):
            continue
        tiers = r.get('protondb_tiers')
        if tiers and (not tier or tier not in tiers):
            continue
        out.append({
            'name': r.get('name'), 'kind': r.get('kind', 'profile'),
            'symptom': r.get('symptom'), 'description': r.get('description', ''),
            'tags': r.get('tags', []), 'env': r.get('env', []),
            'wrappers': r.get('wrappers', []), 'needs_unverified': unknown,
            'launch_options': recipe_launch_string(r), 'source': source,
        })
    return out


# ---- system checks --------------------------------------------------------

def _run(cmd: list[str], timeout: float = 3) -> str | None:
    if not shutil.which(cmd[0]):
        return None
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return r.stdout.strip() if r.returncode == 0 else None


def system_checks(hw: dict | None = None) -> list[dict]:
    """Doctor-style rows (group 'Performance'). Read-only; fixes are commands
    to copy, never run."""
    hw = hw or hardware()
    out = []

    def add(status, title, detail='', fix=''):
        out.append({'group': 'Performance', 'status': status, 'title': title,
                    'detail': detail, 'fix': fix, 'actions': []})

    # sched-ext (CachyOS): a gaming scheduler helps frame pacing under load.
    scx_bins = sorted(p.name for d in os.environ.get('PATH', '').split(':') if d
                      for p in Path(d).glob('scx_*') if p.is_file()) if os.environ.get('PATH') else []
    if scx_bins:
        active = _run(['systemctl', 'is-active', 'scx_loader']) == 'active' or \
            _run(['systemctl', 'is-active', 'scx']) == 'active'
        current = _run(['scxctl', 'get'])
        if active or (current and 'no scx' not in current.lower()):
            add('ok', 'sched-ext scheduler', current or 'running')
        else:
            gp = shutil.which('game-performance')
            add('info', 'No sched-ext scheduler is running',
                f"{len(scx_bins)} schedulers are installed (e.g. scx_lavd) but none is active"
                + (" — game-performance in a game's launch options switches one on while "
                   "it runs." if gp else "."),
                "sudo systemctl enable --now scx_loader   # then pick one: scxctl start "
                "--sched lavd --mode gaming")

    prof = _run(['powerprofilesctl', 'get'])
    if prof == 'power-saver':
        add('warn', 'Power profile is power-saver', 'Games will run noticeably slower.',
            'powerprofilesctl set balanced   # or: performance')
    elif prof:
        add('ok', 'Power profile', prof)

    try:
        mmc = int(Path('/proc/sys/vm/max_map_count').read_text(encoding='utf-8'))
    except (OSError, ValueError):
        mmc = None
    if mmc is not None and mmc < 1048576:
        add('warn', f'vm.max_map_count is low ({mmc})',
            'Some games (and anti-cheat) crash when they run out of memory mappings.',
            "echo 'vm.max_map_count = 2147483642' | sudo tee /etc/sysctl.d/80-gamecompatibility.conf"
            " && sudo sysctl --system")
    elif mmc:
        add('ok', 'vm.max_map_count', str(mmc))

    if resource:
        hard = resource.getrlimit(resource.RLIMIT_NOFILE)[1]
        if hard != resource.RLIM_INFINITY and hard < 524288:
            add('warn', f'Open-file limit is low ({hard})', 'esync needs a high file limit.',
                'Raise DefaultLimitNOFILE in /etc/systemd/system.conf (e.g. 1048576), then reboot')

    if hw['features']['ntsync']:
        add('ok', 'ntsync', '/dev/ntsync is available — recent Proton builds use it for '
                            'faster Windows synchronisation')
    elif Path('/sys/module').exists():
        add('info', 'ntsync not available', 'Kernel 6.14+ has it as a module.',
            'sudo modprobe ntsync   # and add it to /etc/modules-load.d/ntsync.conf')

    tools = {'gamemoderun': 'GameMode', 'game-performance': 'game-performance (CachyOS)',
             'mangohud': 'MangoHud', 'gamescope': 'gamescope'}
    have = [label for b, label in tools.items() if shutil.which(b)]
    missing = [label for b, label in tools.items() if not shutil.which(b)]
    add('ok' if have else 'info', 'Gaming tools', ', '.join(have) or 'none installed',
        f"Not installed: {', '.join(missing)}" if missing else '')

    if hw['hybrid']:
        dgpu = next((g for g in hw['gpus'] if not g['integrated']), None)
        igpu = next((g for g in hw['gpus'] if g['integrated']), None)
        if dgpu and igpu:
            add('info', 'Two GPUs', f"Games should use {dgpu['name']} rather than "
                f"{igpu['name']}. If one starts on the integrated GPU, add DRI_PRIME=1 to "
                f"its launch options.")

    for g in hw['gpus']:
        if not g['integrated'] and g['gen']:
            add('ok', 'GPU', f"{g['name']} ({g['gen'].upper()})")
    return out
