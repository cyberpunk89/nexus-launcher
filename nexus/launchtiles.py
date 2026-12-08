"""Launch tiles (w-182): the launch settings a game page (or the base
profile) shows, grouped in eight categories and gated by this PC
(tips.this_pc) and by what the game has (game_facts).

Pure: no OS calls. The facts come in as arguments: `pc` from tips.this_pc,
`game` from game_facts (cached PCGamingWiki + a folder scan done by the
caller). The one file it reads is protongen's parameter catalog (data, read
only): ~/.config/protongen/params.toml when present, else the bundled copy.

    tiles(pc, game|None, prof, changes|None, scope='game'|'base') -> [Category]
    Category = {"id", "title", "tiles": [Tile], "collapsed": str|None}
    Tile = {"key", "label", "on", "value", "state", "owner", "deep", "reason", "keys"}
      state: shown | suggested | not_here | breaks | hidden
    catalog(pc, category=None, query='') -> [{"key", "label", "category", "help",
                                              "values", "default", "risks", "tile"}]
"""

import os
import re
import tomllib
from pathlib import Path

from .launchedit import frame_limit
from .paths import PROTONGEN_CONFIG

BUNDLED_PARAMS = Path(__file__).resolve().parent / 'data' / 'params.toml'
USER_PARAMS = PROTONGEN_CONFIG / 'params.toml'

CATEGORIES = (
    ('display', "Display & HDR"),
    ('upscaling', "Upscaling & frame gen"),
    ('raytracing', "Ray tracing"),
    ('performance', "Performance & power"),
    ('overlays', "Overlays"),
    ('input', "Input & audio"),
    ('fixes', "Compatibility fixes"),
    ('debug', "Logging & debug"),
)
CATEGORY_IDS = tuple(c for c, _t in CATEGORIES)
_COLLAPSED = {'debug': "In protongen: Proton log, Wine trace, DXVK / VKD3D verbose",
              'fixes': "None · add a variable when a fix calls for one"}

# protongen's catalog categories (params.toml `category`) -> ours.
PG_CATEGORY = {
    'Display / Wayland / HDR': 'display',
    'Upscaling & frame-gen': 'upscaling', 'Frame Generation (Lossless Scaling)': 'upscaling',
    'NVIDIA': 'raytracing',
    'Performance / Sync': 'performance', 'DXVK': 'performance', 'VKD3D (D3D12)': 'performance',
    'Hybrid Graphics': 'performance',
    'Overlay / Post-processing': 'overlays',
    'Audio': 'input',
    'Compatibility / Misc': 'fixes', 'Render backend': 'fixes', 'Wine / Overrides': 'fixes',
    'Anti-cheat': 'fixes',
    'Logging / Debug': 'debug',
}
# Single variables that belong elsewhere than their catalog category.
CATEGORY_OF = {
    'VKD3D_CONFIG': 'raytracing', 'VKD3D_FEATURE_LEVEL': 'raytracing',
    'VKD3D_SHADER_MODEL': 'raytracing',
    'MANGOHUD': 'overlays', 'MANGOHUD_CONFIG': 'overlays', 'MANGOHUD_CONFIGFILE': 'overlays',
    'DXVK_HUD': 'overlays',
    'PROTON_USE_SDL': 'input', 'PROTON_NO_STEAMINPUT': 'input', 'PROTON_USE_XALIA': 'input',
    'PROTON_DISABLE_HIDRAW': 'input', 'PROTON_PREFER_SDL': 'input',
    'PROTON_LOG': 'debug', 'PROTON_LOG_DIR': 'debug', 'PROTON_WAIT_ATTACH': 'debug',
    'PROTON_CRASH_REPORT_DIR': 'debug', 'VK_INSTANCE_LAYERS': 'debug',
}
_DEBUG_RE = re.compile(r'(_LOG_LEVEL|_LOG_FILE|_LOG_PATH|_DEBUG|^WINEDEBUG)$')
# Debug variables (of the debug ones above) that make Proton, umu or Wine write
# the game's whole command line into a log: a store's sign-in code on it would
# land there too (cli/sunshine._logs_command_line).
CMDLINE_LOGGERS = ('PROTON_LOG', 'UMU_LOG', 'WINEDEBUG')


def logs_command_line(env) -> bool:
    """`env` ({name: value}) turns on a log that records the command line:
    PROTON_LOG or UMU_LOG set to anything but 0, or WINEDEBUG with a channel
    switched on ('+')."""
    for key in CMDLINE_LOGGERS:
        value = str((env or {}).get(key) or '').strip().strip('\'"').strip()
        if key == 'WINEDEBUG':
            if '+' in value:
                return True
        elif value not in ('', '0'):
            return True
    return False
# Variables that can get a game (or an account) in trouble.
RISKY = {'PROTON_DXVK_GPLASYNC': 'anti-cheat', 'PROTON_EAC_RUNTIME': 'anti-cheat',
         'PROTON_BATTLEYE_RUNTIME': 'anti-cheat'}
_RUNS_CODE_RE = re.compile(r'^(LD_|PYTHON|PERL5|GIO_|DYLD_)|^(BASH_ENV|ENV|PATH|SHELL|IFS)$')

# Wrapper programs (a flat wrapper argv starts a new program at one of these).
WRAPPERS = ('gamescope', 'prime-run', 'game-performance', 'gamemoderun', 'dlss-swapper',
            'dlss-swapper-dll', 'obs-gamecapture', 'strangle', 'pw-jack', 'mangohud')
POWER_MODES = ('game-performance', 'gamemoderun')

# The tiles: key, category, label, deep-dive, the variables/programs it owns.
TILES = (
    ('hdr', 'display', "HDR", None, ('DXVK_HDR', 'ENABLE_HDR_WSI')),
    ('gamescope', 'display', "Gamescope", 'gamescope', ('gamescope',)),
    ('wayland', 'display', "Wine Wayland", None, ('PROTON_ENABLE_WAYLAND',)),
    ('upscaling', 'upscaling', "Upscaling", 'optiscaler',
     ('PROTON_FSR4_UPGRADE', 'PROTON_XESS_UPGRADE', 'PROTON_USE_OPTISCALER',
      'PROTON_OPTISCALER_NAME', 'PROTON_OPTISCALER_CONFIG')),
    ('framegen', 'upscaling', "Frame generation", 'framegen',
     ('LSFGVK_ENV', 'LSFGVK_MULTIPLIER', 'LSFGVK_FLOW_SCALE', 'LSFGVK_PERFORMANCE_MODE',
      'LSFGVK_DLL_PATH')),
    ('dlss', 'upscaling', "DLSS upgrade", None, ('PROTON_DLSS_UPGRADE',)),
    ('rt', 'raytracing', "Ray tracing", None, ('VKD3D_CONFIG',)),
    ('framecap', 'performance', "Frame cap", 'framecap', ('DXVK_FRAME_RATE', 'VKD3D_FRAME_RATE')),
    ('power', 'performance', "Power mode", 'power', POWER_MODES),
    ('ntsync', 'performance', "NTSYNC", None, ('PROTON_NO_NTSYNC', 'PROTON_USE_NTSYNC')),
    ('mangohud', 'overlays', "MangoHud", 'mangohud', ('mangohud', 'MANGOHUD', 'MANGOHUD_CONFIG')),
    ('vkbasalt', 'overlays', "vkBasalt", None, ('ENABLE_VKBASALT',)),
    ('no_hidraw', 'input', "Plain controller input", None, ('PROTON_DISABLE_HIDRAW',)),
)
# launchprofile.perf_state's switches (and lsfg-vk) -> the tile that shows each.
PERF_TILE = {'fps': 'framecap', 'mode': 'power', 'mangohud': 'mangohud', 'wayland': 'wayland',
             'no_hidraw': 'no_hidraw', 'upscaler': 'upscaling', 'gamescope': 'gamescope',
             'lsfg': 'framegen'}
_TILE_OF = {k: t[0] for t in TILES for k in t[4]}
_ON = ('1', 'true', 'yes', 'on')


def tile_of(key: str) -> str | None:
    """The tile that owns a variable or wrapper program."""
    if key.startswith('LSFGVK_'):
        return 'framegen'
    return _TILE_OF.get(key)


# ---- protongen's relevance filter ------------------------------------------

def irrelevance(hw: dict, gpu: str | None, needs) -> str | None:
    """Why an option doesn't apply on this machine, or None if it does: a
    port of protongen's irrelevance() (src/lib/util.ts). Unknown tags read as
    relevant, on purpose (a newer user catalog must still load)."""
    if gpu:
        g = gpu.lower()
        if g == 'nvidia' and not hw.get('nvidia'):
            return "needs NVIDIA GPU"
        if g == 'amd' and not hw.get('amd'):
            return "needs AMD GPU"
        if g == 'intel' and not hw.get('intel'):
            return "needs Intel GPU"
    for n in needs or ():
        if n == 'wayland' and not hw.get('wayland'):
            return "needs Wayland session"
        if n == 'kde' and not hw.get('kde'):
            return "needs KDE Plasma"
        if n == 'ntsync' and not hw.get('ntsync'):
            return "needs /dev/ntsync"
        if n == 'hdr' and not hw.get('hdr'):
            return "needs HDR display"
        if n == 'fsr4' and not hw.get('fsr4'):
            return "needs an RDNA3/RDNA4 GPU (FSR upgrades)"
        if n == 'rdna3' and not hw.get('rdna3'):
            return "RDNA3-only"
        if n == 'rdna4' and not hw.get('rdna4'):
            return "RDNA4-only"
    return None


# ---- the catalog ------------------------------------------------------------

_PARAMS_CACHE: dict = {}


def load_params() -> dict:
    """protongen's parameter catalog: the user's copy when it parses, else
    the bundled one. {'wrapper': [...], 'env': [...]}."""
    for p in (USER_PARAMS, BUNDLED_PARAMS):
        try:
            st = p.stat()
        except OSError:
            continue
        key = (str(p), st.st_mtime_ns, st.st_size)
        if key in _PARAMS_CACHE:
            return _PARAMS_CACHE[key]
        try:
            data = tomllib.loads(p.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            continue
        out = {'wrapper': [w for w in data.get('wrapper', []) if isinstance(w, dict)],
               'env': [e for e in data.get('env', []) if isinstance(e, dict) and e.get('key')]}
        _PARAMS_CACHE[key] = out
        return out
    return {'wrapper': [], 'env': []}


def category_of(key: str, pg_category: str | None = None) -> str:
    if key in CATEGORY_OF:
        return CATEGORY_OF[key]
    if _DEBUG_RE.search(key):
        return 'debug'
    return PG_CATEGORY.get(pg_category or '', 'fixes')


def _risks(key: str, pg_category: str | None) -> list[str]:
    out = []
    if pg_category == 'Anti-cheat' or RISKY.get(key) == 'anti-cheat':
        out.append('anti-cheat')
    if _RUNS_CODE_RE.match(key):
        out.append('runs code')
    return out


# Readable names for catalog variables (params.toml labels only wrappers).
LABELS = {
    'PROTON_MEDIA_FORCE_GST': "Force GStreamer video",
    'PROTON_DXVK_GPLASYNC': "Shader stutter fix (gplasync)",
    'PROTON_DXVK_LOWLATENCY': "Low-latency DXVK",
    'PROTON_USE_WINED3D': "OpenGL renderer (WineD3D)",
    'PROTON_NO_ESYNC': "No esync", 'PROTON_NO_FSYNC': "No fsync",
    'PROTON_USE_SDL': "SDL controller input", 'PROTON_NO_STEAMINPUT': "No Steam Input",
    'PROTON_ENABLE_NVAPI': "NVAPI (DLSS, Reflex)", 'PROTON_HIDE_NVIDIA_GPU': "Hide the NVIDIA GPU",
    'PROTON_FORCE_LARGE_ADDRESS_AWARE': "Large address aware",
    'PROTON_HEAP_DELAY_FREE': "Heap delay free",
    'WINEDLLOVERRIDES': "DLL overrides", 'DXVK_HUD': "DXVK overlay",
    'DXVK_ASYNC': "Async shaders (DXVK)", 'VKD3D_CONFIG': "VKD3D options",
    'VKD3D_FEATURE_LEVEL': "D3D12 feature level", 'VKD3D_SHADER_MODEL': "Shader model",
    'PROTON_WAYLAND_MONITOR': "Wayland monitor", 'WINE_FULLSCREEN_INTEGER_SCALING':
    "Integer scaling", 'HOST_LC_ALL': "Game language", 'WINEALSA_CHANNELS': "Audio channels",
    'ENABLE_LAYER_MESA_ANTI_LAG': "AMD Anti-Lag",
    # Every other variable Add offers (w-190): a help line cut short reads
    # badly ("Set 0", "Write OptiScaler", "Vulkan-side PRIME offload hint,").
    # Performance & power
    'PROTON_NO_NTSYNC': "No NTSYNC", 'LOW_LATENCY_LAYER': "Low-latency layer",
    'PROTON_VKD3D_LOWLATENCY': "Low-latency VKD3D",
    '__NV_PRIME_RENDER_OFFLOAD': "Run on the NVIDIA GPU",
    '__GLX_VENDOR_LIBRARY_NAME': "GLX vendor (PRIME)",
    '__VK_LAYER_NV_optimus': "Vulkan on the NVIDIA GPU (PRIME)",
    'DRI_PRIME': "Run on the discrete GPU", 'VK_DRIVER_FILES': "Vulkan driver (ICD) file",
    'DXVK_CONFIG_FILE': "DXVK config file", 'DXVK_SHADER_CACHE': "DXVK shader cache",
    'DXVK_FILTER_DEVICE_NAME': "DXVK GPU by name", 'DXVK_FILTER_DEVICE_UUID': "DXVK GPU by UUID",
    'DXVK_SHADER_CACHE_PATH': "DXVK shader cache folder",
    'MESA_SHADER_CACHE_MAX_SIZE': "Mesa shader cache size", 'DXVK_CONFIG': "DXVK options",
    'DXVK_FRAME_RATE': "DXVK frame cap", 'DXVK_FRAME_PACE': "DXVK frame pacing",
    'DXVK_SHADER_COMPILATION_METHOD': "Shader compile method (sarek)",
    'DXVK_ALL_CORES': "Shaders on every core (sarek)",
    'PROTON_LOCAL_SHADER_CACHE': "Per-game shader cache", 'VKD3D_FRAME_RATE': "VKD3D frame cap",
    'VKD3D_SHADER_CACHE_PATH': "VKD3D shader cache folder",
    'VKD3D_LOW_LATENCY_OFFSET': "VKD3D frame offset",
    'VKD3D_FILTER_DEVICE_NAME': "VKD3D GPU by name", 'VKD3D_VULKAN_DEVICE': "VKD3D GPU by index",
    'VKD3D_DISABLE_EXTENSIONS': "VKD3D extensions to skip",
    'VKD3D_SWAPCHAIN_PRESENT_MODE': "VKD3D present mode",
    # Compatibility fixes
    'PROTON_NO_D3D12': "No VKD3D (D3D12)", 'PROTON_NO_D3D11': "No DXVK for D3D11",
    'PROTON_NO_D3D10': "No DXVK for D3D10", 'PROTON_NO_D3D9': "No DXVK for D3D9",
    'PROTON_DXVK_D3D8': "DXVK for D3D8", 'PROTON_DXVK_SAREK': "DXVK for older GPUs (sarek)",
    'PROTON_D7VK_DDRAW': "D7VK for DirectDraw", 'FNA3D_FORCE_DRIVER': "FNA3D renderer",
    'PROTON_EAC_RUNTIME': "Easy Anti-Cheat runtime", 'PROTON_BATTLEYE_RUNTIME': "BattlEye runtime",
    'WINE_BLOCK_HOSTS': "Block hosts", 'WINE_WMCLASS': "Window class (WM_CLASS)",
    'WINEUSERSANDBOX': "Keep Wine's user folders apart",
    'PROTON_ADD_CONFIG': "umu compat keywords", 'PROTON_SET_GAME_DRIVE': "Game library as S:",
    'PROTON_OLD_GL_STRING': "Short GL extension string",
    'PROTON_NO_WM_DECORATION': "Wine's own window borders", 'PROTON_ZLUDA': "ZLUDA (PhysX on AMD)",
    'PROTON_DISCORD_BRIDGE': "Discord status bridge",
    'PROTON_GST_VIDEO_ORIENTATION': "Rotate cutscene video",
    'WINE_DO_NOT_CREATE_DXGI_DEVICE_MANAGER': "Video glitch workaround",
    'PROTON_DLL_COPY': "Copy DLLs into the prefix", 'LD_PRELOAD': "Preload libraries",
    # NVIDIA (the ray tracing group)
    'PROTON_DISABLE_NVAPI': "No NVAPI", 'PROTON_FORCE_NVAPI': "Force NVAPI",
    'DXVK_ENABLE_NVAPI': "NVAPI through DXVK",
    '__GL_SHADER_DISK_CACHE_SKIP_CLEANUP': "Keep NVIDIA's shader cache",
    'DXVK_NVAPI_VKREFLEX': "Reflex in Vulkan games",
    'DXVK_NVAPI_DRS_SETTINGS': "NVIDIA driver settings",
    '__GL_SHADER_DISK_CACHE_SIZE': "NVIDIA shader cache size",
    'PROTON_NVIDIA_LIBS': "NVIDIA libraries (PhysX, CUDA)",
    'PROTON_NVIDIA_LIBS_NO_32BIT': "NVIDIA libraries, 64-bit only",
    'PROTON_NVIDIA_NVML': "NVIDIA telemetry (nvml)", 'PROTON_NVIDIA_NVCUDA': "CUDA only (nvcuda)",
    'PROTON_NVIDIA_NVENC': "NVENC only", 'PROTON_NVIDIA_NVOPTIX': "OptiX only (nvoptix)",
    # Upscaling & frame gen
    'PROTON_DLSS_UPGRADE': "DLSS upgrade", 'PROTON_DLSS_INDICATOR': "DLSS indicator",
    'PROTON_FSR4_UPGRADE': "FSR 4 upgrade", 'PROTON_FFX4_UPGRADE': "FidelityFX 4 upgrade",
    'PROTON_XESS_UPGRADE': "XeSS upgrade", 'PROTON_FFX3_UPGRADE': "FSR 3.1 upgrade",
    'PROTON_FSR4_INDICATOR': "FSR 4 indicator", 'PROTON_MLFG_UPGRADE': "AMD multi-frame gen",
    'DXIL_SPIRV_CONFIG': "RDNA 3 FSR 4 frame gen fix", 'PROTON_USE_OPTISCALER': "OptiScaler",
    'PROTON_OPTISCALER_NAME': "OptiScaler DLL name",
    'PROTON_OPTISCALER_CONFIG': "OptiScaler.ini settings",
    'PROTON_OPTISCALER_STREAMLINE': "OptiScaler Streamline files",
    'LSFGVK_PROFILE': "lsfg-vk profile", 'DISABLE_LSFGVK': "No lsfg-vk",
    'LSFGVK_ENV': "lsfg-vk from variables", 'LSFGVK_MULTIPLIER': "lsfg-vk multiplier",
    'LSFGVK_FLOW_SCALE': "lsfg-vk flow scale",
    'LSFGVK_PERFORMANCE_MODE': "lsfg-vk performance mode",
    'LSFGVK_DLL_PATH': "Lossless.dll path", 'LSFGVK_PACING_MODE': "lsfg-vk pacing",
    'LSFGVK_OVERRIDE_PRESENT_MODE': "lsfg-vk forces vsync",
    'LSFGVK_PRESERVE_SWAPCHAIN_IMAGE_COUNT': "Keep the swapchain image count",
    'LSFGVK_NO_FP16': "lsfg-vk without FP16", 'LSFGVK_CONFIG': "lsfg-vk config file",
    # Display & HDR
    'PROTON_ENABLE_WAYLAND': "Wine Wayland", 'ENABLE_GAMESCOPE_WSI': "Gamescope WSI layer",
    'DXVK_HDR': "HDR output", 'ENABLE_HDR_WSI': "HDR WSI layer", 'DXVK_NO_HDR': "No HDR",
    'WINE_USE_KWIN_HACKS': "KWin window fixes",
    'WINE_DISABLE_VULKAN_OPWR': "No Vulkan other-process windows",
    # Overlays
    'ENABLE_VKBASALT': "vkBasalt", 'VKBASALT_CONFIG_FILE': "vkBasalt config file",
    'MANGOHUD_CONFIG': "MangoHud options", 'MANGOHUD_CONFIGFILE': "MangoHud config file",
    # Input & audio
    'PROTON_USE_PIPEWIRE': "PipeWire audio", 'WINE_AUDIO_DRIVER': "Wine audio drivers",
    'WINEALSA_SPATIAL': "Surround downmix (ALSA)",
    'PROTON_USE_XALIA': "Xalia gamepad menus",
}
_LABEL_CUT = re.compile(r'\s+(?:to|so|for when|when|—|-|\()\s.*$|[.:;(].*$')


def label_for(key: str, e: dict | None = None) -> str:
    """A readable name for a variable: LABELS, else the catalog's own label,
    else the start of its help line, else the name itself."""
    if key in LABELS:
        return LABELS[key]
    e = e if e is not None else _catalog_by_key().get(key) or {}
    if e.get('label'):
        return str(e['label'])
    text = re.sub(r'^[\w .-]{1,20}:\s+', '', str(e.get('help') or ''))   # "CachyOS: ..."
    text = _LABEL_CUT.sub('', text).strip()
    text = text[:1].upper() + text[1:]
    if len(text) > 40:
        text = text[:40].rsplit(' ', 1)[0]
    words = text.split()
    while words and words[-1].lower() in ('for', 'the', 'of', 'a', 'an', 'on', 'to', 'and',
                                          'with', 'by', 'in', 'from'):
        words.pop()
    if len(words) < 2:                         # "CachyOS": the name, readable
        name = re.sub(r'^PROTON_', '', key).replace('_', ' ').lower()
        return name[:1].upper() + name[1:] if e else key
    return ' '.join(words)


def _entry(e: dict) -> dict:
    key = str(e['key'])
    vals = e.get('values')
    return {'key': key, 'label': label_for(key, e),
            'category': category_of(key, e.get('category')), 'help': str(e.get('help') or ''),
            'values': [str(v) for v in vals] if isinstance(vals, list) else [],
            'default': (str(e['default_value']) if e.get('default_value') is not None
                        else None),
            'risks': _risks(key, e.get('category')), 'tile': tile_of(key)}


def _catalog_by_key() -> dict:
    return {str(e['key']): e for e in load_params()['env']}


def catalog(pc: dict | None, category: str | None = None, query: str = '') -> list[dict]:
    """The variables a user can add: protongen's catalog in our categories,
    debug ones never (they live in protongen), and with `pc` only those this
    PC can run. `query` matches the name, label or help."""
    q = (query or '').strip().lower()
    out = []
    for e in load_params()['env']:
        item = _entry(e)
        if item['category'] == 'debug' or (category and item['category'] != category):
            continue
        if pc is not None and irrelevance(pc, e.get('gpu'), e.get('needs') or ()):
            continue
        if q and not any(q in s.lower() for s in (item['key'], item['label'], item['help'])):
            continue
        out.append(item)
    return out


def wrapper_pkgs() -> dict:
    """{program: package} from the catalog's wrappers (install hints)."""
    return {str(w.get('requires') or w['key']): str(w['pkg'])
            for w in load_params()['wrapper'] if w.get('key') and w.get('pkg')}


# ---- game facts -------------------------------------------------------------

_YES = ('true', 'limited', 'always on', 'hackable')
_UPSCALER_NAMES = (('dlss', 'dlss'), ('fsr', 'fsr'), ('fidelityfx', 'fsr'), ('xess', 'xess'))


def _support(pcgw: dict, label: str) -> bool | None:
    v = ((pcgw or {}).get('support') or {}).get(label)
    return None if v is None else v in _YES


def game_facts(pcgw: dict | None, dlls: dict | None) -> dict:
    """What a game has, from its cached PCGamingWiki page and the DLLs found
    in its folder: rt, hdr, frame_gen (True/False/None = unknown), the
    upscalers it ships (dlss, fsr, xess, ...) and the DLL paths."""
    dlls = {k: (dlls or {}).get(k) for k in ('dlss', 'fsr', 'xess', 'optiscaler')}
    ups: list[str] = []
    for tech in (pcgw or {}).get('upscaling_tech') or []:
        low = tech.lower()
        name = next((n for pat, n in _UPSCALER_NAMES if low.startswith(pat)),
                    low.split()[0] if low.split() else '')
        if name and name not in ups:
            ups.append(name)
    for k in ('dlss', 'fsr', 'xess'):
        if dlls[k] and k not in ups:
            ups.append(k)
    ups.sort(key=lambda n: (['dlss', 'fsr', 'xess'] + [n]).index(n))
    fg = _support(pcgw, 'Frame generation')
    if (pcgw or {}).get('framegen_tech'):
        fg = True
    return {'rt': _support(pcgw, 'Ray tracing'), 'hdr': _support(pcgw, 'HDR'),
            'frame_gen': fg, 'upscalers': ups, 'dlls': dlls}


# ---- tiles ------------------------------------------------------------------

def _segments(wrappers) -> list[list[str]]:
    segs: list[list[str]] = []
    for tok in wrappers or ():
        tok = str(tok)
        if (not segs or segs[-1][-1:] == ['--'] or os.path.basename(tok) in WRAPPERS
                or tok.startswith('/')):
            segs.append([tok])
        else:
            segs[-1].append(tok)
    return segs


def _gamescope_value(seg: list[str]) -> str:
    flags = {'-W': 'w', '--output-width': 'w', '-H': 'h', '--output-height': 'h',
             '-r': 'r', '--nested-refresh': 'r'}
    g, it = {}, iter(seg[1:])
    for tok in it:
        if tok == '--':
            break
        if tok in flags:
            g[flags[tok]] = next(it, '')
    if not (g.get('w') and g.get('h')):
        return 'on'
    return f"{g['w']}x{g['h']}" + (f"@{g['r']}" if g.get('r') else '')


def _read(prof: dict) -> tuple[dict, dict]:
    env = {str(k): str(v) for k, v in (prof or {}).get('env') or []}
    segs = {os.path.basename(s[0]): s for s in _segments((prof or {}).get('wrappers'))}
    return env, segs


def _state_of(key: str, env: dict, segs: dict, prof: dict) -> tuple[bool, bool, str | None]:
    """(set, on, value) of a named tile."""
    if key == 'hdr':
        gs = segs.get('gamescope') or []
        on = env.get('DXVK_HDR') in _ON or env.get('ENABLE_HDR_WSI') in _ON \
            or '--hdr-enabled' in gs
        return ('DXVK_HDR' in env or 'ENABLE_HDR_WSI' in env or '--hdr-enabled' in gs), on, None
    if key == 'gamescope':
        seg = segs.get('gamescope')
        return bool(seg), bool(seg), _gamescope_value(seg) if seg else None
    if key == 'wayland':
        return 'PROTON_ENABLE_WAYLAND' in env, env.get('PROTON_ENABLE_WAYLAND') == '1', None
    if key == 'upscaling':
        value = ('optiscaler' if env.get('PROTON_USE_OPTISCALER') == '1' else
                 'fsr4' if env.get('PROTON_FSR4_UPGRADE') == '1' else
                 'xess' if env.get('PROTON_XESS_UPGRADE') == '1' else None)
        is_set = any(k in env for k in ('PROTON_FSR4_UPGRADE', 'PROTON_XESS_UPGRADE',
                                        'PROTON_USE_OPTISCALER'))
        return is_set, bool(value), value
    if key == 'framegen':
        mult = env.get('LSFGVK_MULTIPLIER') or str(((prof or {}).get('lsfg') or {})
                                                    .get('multiplier') or '')
        is_set = any(k.startswith('LSFGVK_') for k in env) or bool(mult)
        return is_set, bool(mult) and mult != '1', f"{mult}×" if mult else None
    if key == 'dlss':
        return 'PROTON_DLSS_UPGRADE' in env, env.get('PROTON_DLSS_UPGRADE') == '1', None
    if key == 'rt':
        items = [i.strip() for i in env.get('VKD3D_CONFIG', '').split(',')]
        on = 'dxr' in items or 'dxr11' in items
        return on, on, None
    if key == 'framecap':
        lim = frame_limit(env)                 # the game's layer or MangoHud's fps_limit
        on = lim['fps'] > 0
        return ('DXVK_FRAME_RATE' in env or 'VKD3D_FRAME_RATE' in env or on), on, \
            str(lim['fps']) if on else None
    if key == 'power':
        mode = next((m for m in POWER_MODES if m in segs), None)
        return bool(mode), bool(mode), mode
    if key == 'ntsync':
        off = env.get('PROTON_NO_NTSYNC') in _ON
        return ('PROTON_NO_NTSYNC' in env or 'PROTON_USE_NTSYNC' in env), not off, \
            None if 'PROTON_NO_NTSYNC' in env else 'default'
    if key == 'mangohud':
        on = 'mangohud' in segs or env.get('MANGOHUD') == '1'
        return on or 'MANGOHUD_CONFIG' in env, on, None
    if key == 'vkbasalt':
        return 'ENABLE_VKBASALT' in env, env.get('ENABLE_VKBASALT') == '1', None
    if key == 'no_hidraw':
        return ('PROTON_DISABLE_HIDRAW' in env, env.get('PROTON_DISABLE_HIDRAW') == '1', None)
    return False, False, None


def _tool(pc: dict, name: str) -> bool:
    return bool((pc.get('tools') or {}).get(name))


def _can(key: str, value, pc: dict) -> str | None:
    """Why this PC can't run a tile (None: it can)."""
    if key == 'hdr' and not pc.get('hdr'):
        return "needs HDR display"
    if key == 'gamescope' and not _tool(pc, 'gamescope'):
        return "gamescope isn't installed"
    if key == 'wayland' and not pc.get('wayland'):
        return "needs Wayland session"
    if key == 'upscaling' and value == 'fsr4' and not pc.get('fsr4'):
        return "needs an RDNA3/RDNA4 GPU (FSR upgrades)"
    if key == 'framegen' and not _tool(pc, 'lsfg'):
        return "lsfg-vk isn't installed"
    if key == 'dlss' and not pc.get('nvidia'):
        return "needs NVIDIA GPU"
    if key == 'rt' and not pc.get('rt'):
        return "needs a ray tracing GPU (RDNA 2+, RTX, Arc)"
    if key == 'power':
        if value and not _tool(pc, value):
            return f"{value} isn't installed"
        if not value and not any(_tool(pc, m) for m in POWER_MODES):
            return "game-performance / GameMode isn't installed"
    if key == 'ntsync' and not pc.get('ntsync'):
        return "needs /dev/ntsync"
    if key == 'mangohud' and not _tool(pc, 'mangohud'):
        return "MangoHud isn't installed"
    if key == 'vkbasalt' and not _tool(pc, 'vkbasalt'):
        return "vkBasalt isn't installed"
    return None


_BREAKS = ('gamescope', 'power', 'mangohud')        # a wrapper the launch can't start


def _suggest(key: str, pc: dict, game: dict | None, scope: str) -> dict | None:
    """{'game', 'pc'} reasons when the tile is worth turning on here."""
    g = game or {}
    base = scope == 'base'
    if key == 'hdr' and pc.get('hdr') and (base or g.get('hdr')):
        return {'game': None if base else "Has HDR (PCGamingWiki)", 'pc': "HDR display"}
    if key == 'wayland' and pc.get('wayland'):
        return {'game': None, 'pc': "Wayland session"}
    if key == 'upscaling' and pc.get('fsr4') and (base or g.get('upscalers')):
        return {'game': None if base else
                f"Has {', '.join(u.upper() if len(u) <= 4 else u for u in g['upscalers'])}",
                'pc': "RDNA 3/4 GPU"}
    if key == 'framegen' and not base and g.get('frame_gen') and _tool(pc, 'lsfg'):
        return {'game': "Lists frame generation", 'pc': "lsfg-vk installed"}
    if key == 'dlss' and pc.get('nvidia') and (base or 'dlss' in (g.get('upscalers') or [])):
        return {'game': None if base else "Has DLSS", 'pc': "NVIDIA GPU"}
    if key == 'rt' and not base and g.get('rt') and pc.get('rt'):
        return {'game': "Has ray tracing (PCGamingWiki)", 'pc': "Your GPU runs ray tracing"}
    if key == 'power' and _tool(pc, 'game-performance'):
        return {'game': None, 'pc': "game-performance installed"}
    return None


def _owner(keys, is_set: bool, changed: set, changes, scope: str) -> str | None:
    if not is_set:
        return None
    if scope == 'base':
        return 'base'
    if changes is None:
        return 'game'
    return 'game' if changed & set(keys) else 'base'


def _changed(changes: dict | None) -> set:
    ch = changes or {}
    out = {k for k, _v in ch.get('env') or []} | set(ch.get('unset') or ())
    out |= {os.path.basename(s[0]) for s in ch.get('wrappers') or [] if s}
    out |= {v for v, f in (ch.get('fields') or {}).items() if f}
    if ch.get('args') is not None:
        out.add('args')
    return out


def _make(key, label, deep, keys, is_set, on, value, why_not, sug, owner, breaks) -> dict:
    if is_set:
        state = 'breaks' if breaks else 'not_here' if why_not else 'shown'
    else:
        state = 'hidden' if why_not else 'suggested' if (sug and not on) else 'shown'
    reason = (sug if state == 'suggested' else
              {'game': None, 'pc': why_not} if state in ('not_here', 'breaks') else None)
    return {'key': key, 'label': label, 'on': on, 'value': value, 'state': state,
            'owner': owner, 'deep': deep, 'reason': reason, 'keys': list(keys)}


def tiles(pc: dict, game: dict | None, prof: dict | None, changes: dict | None,
          scope: str = 'game') -> list[dict]:
    """The eight categories of tiles for a game page (`scope='game'`, with
    the game's facts and its changes over the base, None when it doesn't
    follow) or the base profile (`scope='base'`: suggestions from this PC
    alone, every set tile owned by the base). An empty group collapses to one
    line."""
    pc = pc or {}
    prof = prof or {}
    env, segs = _read(prof)
    changed = _changed(changes)
    by_cat: dict = {c: [] for c in CATEGORY_IDS}
    for key, cat, label, deep, keys in TILES:
        is_set, on, value = _state_of(key, env, segs, prof)
        why_not = _can(key, value, pc)
        if scope == 'base' and key == 'upscaling' and not is_set and not pc.get('fsr4'):
            why_not = "OptiScaler is set per game"      # the base's only upscaler is FSR 4
        sug = None if is_set else _suggest(key, pc, game, scope)
        breaks = is_set and key in _BREAKS and bool(why_not)
        by_cat[cat].append(_make(key, label, deep, keys, is_set, on, value, why_not, sug,
                                 _owner(keys, is_set, changed, changes, scope), breaks))
    # Proton 11 has NTSYNC on by default and no longer reads the old
    # PROTON_USE_NTSYNC: the NTSYNC tile flags it (and offers Remove); it is
    # never dropped without asking.
    if 'PROTON_USE_NTSYNC' in env:
        next(t for t in by_cat['performance'] if t['key'] == 'ntsync')['legacy'] = \
            ['PROTON_USE_NTSYNC']
    # Wrappers and variables no tile owns get tiles of their own.
    labels = {str(w.get('requires') or w['key']): str(w.get('label') or w['key'])
              for w in load_params()['wrapper'] if w.get('key')}
    for name, seg in segs.items():
        if tile_of(name):
            continue
        missing = None if seg[0].startswith('/') or _tool(pc, name) else f"{name} isn't installed"
        by_cat['performance'].append(_make(
            name, labels.get(name, name), None, (name,), True, True,
            ' '.join(seg[1:]) or None, missing, None,
            _owner((name,), True, changed, changes, scope), bool(missing)))
    known = _catalog_by_key()
    rt_on = _state_of('rt', env, segs, prof)[1]
    for var, value in env.items():
        # VKD3D_CONFIG is the ray tracing tile's only when it turns dxr on.
        if tile_of(var) and not (var == 'VKD3D_CONFIG' and not rt_on):
            continue
        e = known.get(var, {})
        cat = category_of(var, e.get('category'))
        if cat == 'debug':
            continue
        why_not = irrelevance(pc, e.get('gpu'), e.get('needs') or ()) if e else None
        by_cat[cat].append(_make(var, label_for(var, e), None, (var,), True,
                                 value not in ('', '0'), value, why_not, None,
                                 _owner((var,), True, changed, changes, scope), False))
    out = []
    for cid, title in CATEGORIES:
        ts = by_cat[cid]
        shown = [t for t in ts if t['state'] != 'hidden']
        out.append({'id': cid, 'title': title, 'tiles': ts,
                    'collapsed': None if shown else _COLLAPSED.get(cid,
                                                                   "Nothing here for this PC")})
    return out
