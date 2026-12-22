"""Read-only view of the games other launchers own: installed Steam games
(library folders + app manifests + per-user play stats + cached art) and
installed Heroic store games (Epic / GOG / Amazon). Nothing here writes to
Steam's or Heroic's files."""

import json
import os
import re
import threading
import time
from datetime import datetime
from pathlib import Path

from . import net, platform

# Steam "apps" that are runtimes/tools, not games.
TOOL_APPIDS = {228980, 1070560, 1391110, 1628350, 4183110, 1493710, 2180100,
               961940, 1113280, 1245040, 1420170, 1580130, 1826330, 2230260,
               2348590, 2805730, 3658110}
TOOL_NAME_RE = re.compile(r'^(Proton\b|Steam Linux Runtime|Steamworks Common|'
                          r'SteamVR|Steam Audio)', re.IGNORECASE)

# appmanifest StateFlags bits (Steam's EAppState).
STATE_UPDATE_REQUIRED = 0x2
STATE_FULLY_INSTALLED = 0x4
STATE_UPDATE_RUNNING = 0x100
STATE_UPDATE_PAUSED = 0x200
STATE_UPDATE_STARTED = 0x400
STATE_PREALLOCATING = 0x80000        # phase bits a manifest may carry
STATE_DOWNLOADING = 0x100000
STATE_STAGING = 0x200000
STATE_COMMITTING = 0x400000
STATE_VALIDATING = 0x800000

STEAM_CDN = "https://steamcdn-a.akamaihd.net/steam/apps/{appid}/{file}"


def _load_vdf(path: Path) -> dict:
    """Parse a text-mode .vdf. {} on any failure: no python-vdf, no file, or a
    truncated one (python-vdf raises SyntaxError and friends on those)."""
    try:
        import vdf
        with open(path, encoding='utf-8', errors='replace') as f:
            return vdf.load(f)
    except (OSError, ValueError, ImportError, SyntaxError, EOFError, KeyError,
            TypeError, AttributeError):
        return {}


def _ci(node, *keys):
    """Case-insensitive nested lookup; {} when any level is missing."""
    for key in keys:
        if not isinstance(node, dict):
            return {}
        node = next((v for k, v in node.items() if k.lower() == key.lower()), {})
    return node


def _int(v, default=0) -> int:
    try:
        return int(v)
    except (TypeError, ValueError):
        return default


def library_paths(steam_root: Path) -> list[Path]:
    """Every Steam library folder libraryfolders.vdf names, the root's own
    first, without checking that they exist (a dead network mount would hang
    the check; the caller stats them where it can afford to wait)."""
    out = [steam_root]
    for cand in (steam_root / 'steamapps' / 'libraryfolders.vdf',
                 steam_root / 'config' / 'libraryfolders.vdf'):
        found = []
        data = _ci(_load_vdf(cand), 'libraryfolders')
        for entry in data.values() if isinstance(data, dict) else ():
            p = entry.get('path') if isinstance(entry, dict) else entry
            if p and Path(p) not in out and Path(p) not in found:
                found.append(Path(p))
        if found:
            out += found
            break
    return out


def library_folders(steam_root: Path) -> list[Path]:
    """Every Steam library folder (the root's own first), existing ones only."""
    return [p for p in library_paths(steam_root) if p.is_dir()]


def is_tool(appid: int, name: str) -> bool:
    return appid in TOOL_APPIDS or bool(TOOL_NAME_RE.match(name or ''))


def _play_cache() -> Path:
    from .paths import CACHE_DIR
    return CACHE_DIR / 'steam-playstats.json'


def play_stats(steam_root: Path, cache_file: Path | None = None) -> dict[int, dict]:
    """{appid: {'last': unix, 'minutes': int}} from every account's
    localconfig.vdf, merged by max (last played / play time). The digest is
    kept on disk keyed by those files' size and mtime: localconfig.vdf runs
    to megabytes on a big account, and the library is read after every job."""
    out: dict[int, dict] = {}
    base = steam_root / 'userdata'
    if not base.is_dir():
        return out
    files = sorted(base.glob('*/config/localconfig.vdf'))
    try:
        key = [[str(p), p.stat().st_mtime_ns, p.stat().st_size] for p in files]
    except OSError:
        key = None
    cache_file = cache_file or _play_cache()
    if key is not None:
        try:
            hit = json.loads(cache_file.read_text(encoding='utf-8'))
            if hit.get('key') == key:
                return {int(a): v for a, v in hit['stats'].items()}
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            pass
    out = _parse_play_stats(files)
    if key is not None:
        net.save_json(cache_file, {'key': key, 'stats': out})
    return out


def _parse_play_stats(files) -> dict[int, dict]:
    out: dict[int, dict] = {}
    for cfg in files:
        apps = _ci(_load_vdf(cfg), 'UserLocalConfigStore', 'Software', 'Valve', 'Steam', 'apps')
        for aid, v in apps.items() if isinstance(apps, dict) else ():
            if not isinstance(v, dict):
                continue
            appid = _int(aid, -1)
            if appid < 0:
                continue
            cur = out.setdefault(appid, {'last': 0, 'minutes': 0})
            cur['last'] = max(cur['last'], _int(_ci(v, 'LastPlayed') or 0))
            cur['minutes'] = max(cur['minutes'], _int(_ci(v, 'Playtime') or 0))
    return out


_libc = None                # None: not loaded yet; False: no statx here (looked once)


def birth_time(path) -> float | None:
    """When a file or directory was created (statx STATX_BTIME), which
    os.stat doesn't expose on Linux. None where the kernel or filesystem
    can't say. A game folder's birth time is its real install date; the
    appmanifest's mtime moves with every update."""
    global _libc
    if _libc is False:
        return None
    import ctypes
    import ctypes.util
    try:
        if _libc is None:
            # Asked once: where there's no libc with statx (Windows), trying
            # again for every game cost a scan of 500 games ~40 ms.
            try:
                lib = ctypes.CDLL(ctypes.util.find_library('c') or 'libc.so.6', use_errno=True)
                lib.statx                           # noqa: B018 — AttributeError if missing
            except (OSError, AttributeError):
                _libc = False
                return None
            _libc = lib
        buf = ctypes.create_string_buffer(256)       # struct statx
        AT_FDCWD, STATX_BTIME = -100, 0x800
        if _libc.statx(AT_FDCWD, str(path).encode(), 0, STATX_BTIME, buf) != 0:
            return None
        mask = int.from_bytes(buf.raw[0:4], 'little')
        if not mask & STATX_BTIME:
            return None
        sec = int.from_bytes(buf.raw[80:88], 'little', signed=True)  # stx_btime.tv_sec
        return float(sec) if sec > 0 else None
    except (OSError, AttributeError, ValueError):
        return None


_ART_INDEX: dict[Path, tuple[float, dict[int, list[str]], set[int]]] = {}


def _art_index(cache: Path) -> tuple[dict[int, list[str]], set[int]]:
    """One listing of the library cache: old-style `<appid>_<file>` art by
    appid, and the appids that have a newer-style `<appid>/` folder. A glob
    or an is_dir() per game re-lists or stats it every time: thousands of
    files and a stat per owned game, slow on Windows. Rebuilt when the folder
    changes (a new game's folder or file changes its mtime)."""
    try:
        mtime = cache.stat().st_mtime
    except OSError:
        return {}, set()
    hit = _ART_INDEX.get(cache)
    if hit and hit[0] == mtime:
        return hit[1], hit[2]
    flat: dict[int, list[str]] = {}
    dirs: set[int] = set()
    try:
        with os.scandir(cache) as it:
            for e in it:
                if e.name.isdigit():
                    if e.is_dir():
                        dirs.add(int(e.name))
                    continue
                head, sep, _rest = e.name.partition('_')
                if sep and head.isdigit() and e.is_file():
                    flat.setdefault(int(head), []).append(e.path)
    except OSError:
        return {}, set()
    _ART_INDEX[cache] = (mtime, flat, dirs)
    return flat, dirs


def _files_under(d: str) -> list[str]:
    """Every file below `d`, with os.scandir (its entries know file from
    folder without a stat on Windows; rglob stats each one)."""
    out: list[str] = []
    try:
        with os.scandir(d) as it:
            entries = list(it)
    except OSError:
        return out
    for e in entries:
        try:
            if e.is_file():
                out.append(e.path)
            elif e.is_dir():
                out += _files_under(e.path)
        except OSError:
            continue
    return out


def art(steam_root: Path, appid: int) -> dict:
    """Local art paths from Steam's library cache. Newer clients store
    `librarycache/<appid>/<hash>/<file>`, older ones `<appid>_<file>`."""
    cache = steam_root / 'appcache' / 'librarycache'
    found: dict[str, str] = {}
    wanted = {
        'cover': ('library_600x900', 'library_capsule'),
        'hero': ('library_hero',),
        'hero_blur': ('library_hero_blur',),
        'logo': ('logo',),
        'header': ('library_header', 'header'),
    }
    flat, dirs = _art_index(cache)
    files = _files_under(str(cache / str(appid))) if appid in dirs else []
    files += flat.get(appid, [])
    stems = {}
    for f in files:
        stem = os.path.splitext(os.path.basename(f))[0].removeprefix(f'{appid}_')
        stems.setdefault(stem, f)
    for kind, names in wanted.items():
        for n in names:
            if n in stems:
                found[kind] = stems[n]
                break
    return found


def _art_fields(steam_root: Path, appid: int) -> dict:
    """Local library art for an appid (installed or not — Steam caches art
    for every owned game), with Steam's CDN as the fallback."""
    a = art(steam_root, appid)

    def cdn(have, file):
        return None if have else STEAM_CDN.format(appid=appid, file=file)
    return {
        'cover': a.get('cover'), 'hero': a.get('hero'), 'hero_blur': a.get('hero_blur'),
        'logo': a.get('logo'), 'wide': a.get('header'),
        'cover_url': cdn(a.get('cover'), 'library_600x900.jpg'),
        'hero_url': cdn(a.get('hero'), 'library_hero.jpg'),
        'logo_url': cdn(a.get('logo'), 'logo.png'),
        'wide_url': cdn(a.get('header'), 'header.jpg'),
    }


# --------------------------------------------------------------------------
# Download progress: the app manifest alone moves in jumps (Steam saves it
# rarely mid-download), so logs/content_log.txt says which phase it is in
# and how fast the download goes.
# --------------------------------------------------------------------------

LOG_WINDOW = 256 * 1024          # first read: the end of the file only
LOG_FRESH = 300                  # a log idle this long means Steam is not running
RATE_FRESH = 180                 # Steam logs the rate about once a minute
_LOG_LINE = re.compile(r'^\[(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)\] AppID (\d+) App update changed : (.*)$')
_RATE_LINE = re.compile(r'^\[(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)\] Current download rate: ([\d.]+) Mbps')
_log_cache: dict[str, dict] = {}
_log_lock = threading.Lock()       # downloads() and scan() run in worker threads


def _log_ts(text: str) -> float:
    try:
        return datetime.strptime(text, '%Y-%m-%d %H:%M:%S').timestamp()
    except ValueError:
        return 0.0


def _phase(tokens: set[str]) -> str | None:
    """The phase a content_log state line names (None: nothing to say)."""
    low = {t.lower() for t in tokens}
    if low & {'paused', 'suspended', 'stopping'}:
        return 'paused'
    if 'downloading' in low:
        return 'downloading'
    if 'preallocating' in low:
        return 'preallocating'
    if any(t.startswith('verifying') for t in low):
        return 'verifying'
    if low & {'staging', 'committing', 'running script'}:
        return 'installing'
    return None


def _read_log(path: Path, key: str, st) -> None:
    """Bring the cache for `path` up to date (caller holds _log_lock)."""
    with open(path, 'rb') as f:
        head = f.read(64)
        c = _log_cache.get(key)
        if c:
            f.seek(max(0, c['pos'] - 32))
            if f.read(min(32, c['pos'])) != c['tail']:              # rewritten in place
                c = None
        if not c or st.st_size < c['pos'] or head != c['head']:     # new, truncated, rotated
            c = {'pos': max(0, st.st_size - LOG_WINDOW), 'head': head, 'tail': b'', 'apps': {},
                 'rate': (0.0, 0.0), 'size': -1, 'mtime': -1}
            _log_cache[key] = c
            skip_first = c['pos'] > 0
        else:
            skip_first = False
        if (st.st_size, st.st_mtime_ns) != (c['size'], c['mtime']):
            f.seek(c['pos'])
            data = f.read(st.st_size - c['pos'])
            cut = data.rfind(b'\n') + 1                             # whole lines only
            lines = data[:cut].decode('utf-8', 'replace').splitlines()
            if skip_first and lines:
                lines = lines[1:]                                   # began mid-line
            for line in lines:
                m = _LOG_LINE.match(line)
                if m:
                    tokens = {t.strip() for t in m.group(3).split(',') if t.strip()}
                    tokens.discard('Running Update')
                    ph = _phase(tokens)
                    if ph:
                        c['apps'][int(m.group(2))] = (ph, _log_ts(m.group(1)))
                    else:
                        c['apps'].pop(int(m.group(2)), None)
                    continue
                m = _RATE_LINE.match(line)
                if m:
                    c['rate'] = (_log_ts(m.group(1)), float(m.group(2)) * 1e6 / 8)
            c['pos'] += cut                       # only once the lines were read
            f.seek(max(0, c['pos'] - 32))
            c['tail'] = f.read(min(32, c['pos']))
            c['size'], c['mtime'] = st.st_size, st.st_mtime_ns


def content_log(steam_root: Path) -> dict:
    """What Steam's logs/content_log.txt says right now:
    {'apps': {appid: (phase, epoch)}, 'rate': bytes/s or 0, 'fresh': bool}.
    The newest "AppID N App update changed" line per app wins; a line with no
    state (None) clears it. Only the end of the file is read the first time
    (LOG_WINDOW); after that only what was appended since, so a poll costs
    a stat and a few KB. Nothing when the file is missing or Steam has not
    written to it for LOG_FRESH seconds (a stale log must not claim a phase)."""
    path = steam_root / 'logs' / 'content_log.txt'
    key = str(path)
    try:
        st = path.stat()
        with _log_lock:
            _read_log(path, key, st)
            c = _log_cache[key]
            apps, (when, bps) = dict(c['apps']), c['rate']
    except (OSError, KeyError):                 # no file, a share violation, rotated mid-read
        with _log_lock:
            c = _log_cache.get(key)
            if not c:
                return {'apps': {}, 'rate': 0.0, 'fresh': False, 'n_dl': 0}
            apps, (when, bps) = dict(c['apps']), c['rate']
        try:
            st = path.stat()
        except OSError:
            return {'apps': {}, 'rate': 0.0, 'fresh': False, 'n_dl': 0}
    fresh = time.time() - st.st_mtime < LOG_FRESH
    apps = apps if fresh else {}
    return {'apps': apps,
            'rate': bps if fresh and time.time() - when < RATE_FRESH else 0.0,
            'fresh': fresh,
            'n_dl': sum(1 for ph, _t in apps.values() if ph == 'downloading')}


def download_progress(st: dict, flags: int, mtime: float | None, log: dict | None,
                      now: float | None = None) -> dict:
    """{done, total, paused, phase, rate, eta} for one app that is not fully
    installed, from its manifest `st` (AppState), StateFlags, the manifest's
    mtime and content_log()'s answer.

    phase: 'downloading' | 'installing' (staging and committing files, with
    BytesStaged / BytesToStage as done / total) | 'preallocating' | 'verifying'
    (both without figures) | 'paused'. done / total always belong to the phase.
    The log only counts while the manifest says the app is updating, so an old
    state from a past session never overrides it. While downloading, the bytes
    are the manifest's plus what the logged rate says arrived since Steam last
    saved it, held under 99% of the total so the bar never claims more than
    the next real value can contradict."""
    now = now if now is not None else time.time()
    dl, to_dl = _int(_ci(st, 'BytesDownloaded')), _int(_ci(st, 'BytesToDownload'))
    staged, to_stage = _int(_ci(st, 'BytesStaged')), _int(_ci(st, 'BytesToStage'))
    active = bool(flags & (STATE_UPDATE_RUNNING | STATE_UPDATE_STARTED))
    paused = bool(flags & STATE_UPDATE_PAUSED)
    seen = (log.get('apps') or {}).get(_int(_ci(st, 'appid'), -1)) \
        if log and active and not paused else None
    phase = seen[0] if seen else None
    if phase is None and active and not paused:      # the manifest's own phase bits
        for bit, name in ((STATE_VALIDATING, 'verifying'), (STATE_COMMITTING, 'installing'),
                          (STATE_STAGING, 'installing'), (STATE_DOWNLOADING, 'downloading'),
                          (STATE_PREALLOCATING, 'preallocating')):
            if flags & bit:
                phase = name
                break
    if paused or phase == 'paused':
        phase = 'paused'
    elif phase is None:                          # nothing says: the numbers do, if it runs
        phase = 'installing' if active and to_dl and dl >= to_dl and to_stage \
            and (seen or log and log.get('fresh') or flags & STATE_UPDATE_RUNNING) \
            else 'downloading'
    out = {'done': dl, 'total': to_dl, 'paused': phase == 'paused', 'phase': phase,
           'rate': 0.0, 'eta': None}
    if phase == 'installing':
        out.update(done=staged, total=to_stage)
    elif phase in ('preallocating', 'verifying'):
        out.update(done=0, total=0)
    elif phase == 'downloading' and log and log.get('rate') and to_dl and dl < to_dl \
            and log.get('n_dl') == 1:               # the logged rate is one figure for all apps
        rate = log['rate']
        start = max(mtime or 0, seen[1] if seen else 0)   # since the later of save and state line
        since = now - start if start else None
        if since is not None and 0 <= since <= 2 * RATE_FRESH:
            est = min(dl + rate * since, to_dl * 0.99)
            out.update(done=int(max(dl, est)), rate=rate, eta=int((to_dl - est) / rate))
        else:
            out.update(rate=rate)
    return out


def _mtime(path: Path) -> float | None:
    try:
        return path.stat().st_mtime
    except OSError:
        return None


def _manifests(lib: Path):
    """(manifest file, parsed AppState, appid, name) for each game manifest in
    a library folder; tools and unreadable manifests left out."""
    for acf in sorted((lib / 'steamapps').glob('appmanifest_*.acf')):
        st = _ci(_load_vdf(acf), 'AppState')
        appid = _int(_ci(st, 'appid'), -1)
        name = _ci(st, 'name') or ''
        if appid < 0 or is_tool(appid, name):
            continue
        yield acf, st, appid, name


def installed_app(steam_root: Path, appid: int) -> dict | None:
    """One installed Steam game by appid, without a library scan:
    {appid, name, install_dir, library, compatdata} (paths as text, where
    Steam keeps them; they may not exist). None when no library has it."""
    for lib in library_folders(steam_root):
        for _acf, st, aid, name in _manifests(lib):
            if aid != int(appid):
                continue
            return _app_dict(lib, st, aid, name)
    return None


def _app_dict(lib: Path, st, aid: int, name: str) -> dict:
    idir = _ci(st, 'installdir') or ''
    return {'appid': aid, 'name': name or idir or str(aid), 'library': str(lib),
            'install_dir': str(lib / 'steamapps' / 'common' / idir) if idir else None,
            'compatdata': str(lib / 'steamapps' / 'compatdata' / str(aid))}


def installed_apps(steam_root: Path) -> list[dict]:
    """Every installed Steam game in one pass over the manifests, by name,
    each as installed_app() gives it (a game in two libraries once)."""
    seen: set[int] = set()
    out = []
    for lib in library_folders(steam_root):
        for _acf, st, aid, name in _manifests(lib):
            if aid not in seen:
                seen.add(aid)
                out.append(_app_dict(lib, st, aid, name))
    return sorted(out, key=lambda a: a['name'].lower())


def library_count(lib: Path) -> int:
    """Fully installed games (no tools, no partial downloads) in one library."""
    return sum(1 for _a, st, _i, _n in _manifests(lib)
               if _int(_ci(st, 'StateFlags')) & STATE_FULLY_INSTALLED)


def scan(steam_root: Path, compat_map: dict[str, str] | None = None,
         installing: bool = False) -> list[dict]:
    """Installed Steam games (tools filtered out), newest-played first. With
    `installing`, games Steam is still downloading come too, as
    installed=False with installing={done, total, paused}."""
    stats = play_stats(steam_root)
    log = content_log(steam_root) if installing else None
    compat_map = compat_map or {}
    seen: set[int] = set()
    games = []
    for lib in library_folders(steam_root):
        for acf, st, appid, name in _manifests(lib):
            if appid in seen:
                continue
            flags = _int(_ci(st, 'StateFlags'))
            done = bool(flags & STATE_FULLY_INSTALLED)
            if not done and not installing:
                continue
            seen.add(appid)
            ps = stats.get(appid, {})
            last = max(_int(_ci(st, 'LastPlayed')), ps.get('last', 0))
            installdir = _ci(st, 'installdir') or ''
            # Install date: the game folder's birth time, else the manifest's.
            game_dir = lib / 'steamapps' / 'common' / installdir if installdir else None
            born = birth_time(game_dir) if game_dir else None
            try:
                born = born or acf.stat().st_mtime
                installed = datetime.fromtimestamp(born).isoformat(timespec='seconds')
            except OSError:
                installed = None
            g = {
                'slug': f'steam-{appid}',
                'source': 'steam',
                'appid': appid,
                'installed': done,
                'display_name': name or installdir or str(appid),
                'install_dir': str(lib / 'steamapps' / 'common' / installdir) if installdir else None,
                'library': str(lib),
                'disk_bytes': _int(_ci(st, 'SizeOnDisk')) or None,
                'last_played': datetime.fromtimestamp(last).isoformat(timespec='seconds')
                               if last else None,
                'playtime_minutes': ps.get('minutes', 0),
                'last_updated': _int(_ci(st, 'LastUpdated')) or None,
                'update_pending': done and bool(
                    flags & (STATE_UPDATE_REQUIRED | STATE_UPDATE_RUNNING)),
                'proton': compat_map.get(str(appid)),
                'installed_at': installed if done else None,
                'launcher': f'steam://rungameid/{appid}',
                'install_url': f'steam://install/{appid}',
                'steam': True,
                **_art_fields(steam_root, appid),
            }
            if not done:
                g['installing'] = download_progress(st, flags, _mtime(acf), log)
            games.append(g)
    games.sort(key=lambda g: g['last_played'] or '', reverse=True)
    return games


def steam_owned_entry(steam_root: Path, item: dict, stats: dict | None = None) -> dict:
    """An owned Steam game that isn't installed, from Game-db's library
    (appid, title, playtimeMinutes, lastPlayedAt). Play opens Steam's install
    dialog. `stats` (play_stats) adds the hours Steam still keeps locally after
    an uninstall: Game-db reports none when the profile's game details are
    private, so the larger of the two wins."""
    appid = int(item['appid'])
    ps = (stats or {}).get(appid) or {}
    last = _iso_local(item.get('lastPlayedAt'))
    if ps.get('last'):
        local = datetime.fromtimestamp(ps['last']).isoformat(timespec='seconds')
        last = max(last or '', local)
    return {
        'slug': f'steam-{appid}',
        'source': 'steam',
        'appid': appid,
        'installed': False,
        'display_name': item.get('title') or str(appid),
        'install_dir': None,
        'disk_bytes': None,
        'last_played': last,
        'playtime_minutes': max(_int(item.get('playtimeMinutes')), ps.get('minutes', 0)),
        'launcher': f'steam://rungameid/{appid}',
        'install_url': f'steam://install/{appid}',
        'steam': True,
        **_art_fields(steam_root, appid),
    }


def heroic_downloads(heroic_cfg: Path | None) -> set[str]:
    """App names in Heroic's download queue."""
    try:
        d = json.loads((heroic_cfg / 'store' / 'download-manager.json').read_text(encoding='utf-8'))
    except (OSError, ValueError, TypeError):
        return set()
    q = d.get('queue') if isinstance(d, dict) else None
    return {(i.get('params') or {}).get('appName') for i in q or () if isinstance(i, dict)} - {None}


HEROIC_CONFIG_DIRS = [
    Path.home() / ".config/heroic",
    Path.home() / ".var/app/com.heroicgameslauncher.hgl/config/heroic",
]


def find_heroic_config() -> Path | None:
    """Heroic's config dir (native install preferred, then Flatpak)."""
    for d in HEROIC_CONFIG_DIRS:
        if (d / "config.json").exists() or (d / "sideload_apps").is_dir():
            return d
    return None


def downloads(steam_root: Path, heroic_cfg: Path | None = None) -> dict:
    """What Steam and Heroic are downloading, read cheaply — app manifests
    and Heroic's queue only, no art, play stats or store caches — so the GUI
    can follow a download every few seconds without a full library scan.
    `steam` maps appid -> download_progress() (done, total, paused, phase, rate, eta); `steam_installed` lists the
    fully installed appids (a finished download moves there)."""
    steam, installed = {}, []
    log = None
    for lib in library_folders(steam_root):
        for acf in (lib / 'steamapps').glob('appmanifest_*.acf'):
            st = _ci(_load_vdf(acf), 'AppState')
            appid = _int(_ci(st, 'appid'), -1)
            if appid < 0:
                continue
            flags = _int(_ci(st, 'StateFlags'))
            if flags & STATE_FULLY_INSTALLED:
                installed.append(appid)
            else:
                log = log or content_log(steam_root)       # read once, only when needed
                steam[appid] = download_progress(st, flags, _mtime(acf), log)
    return {'steam': steam, 'steam_installed': sorted(installed),
            'heroic': sorted(heroic_downloads(heroic_cfg)) if heroic_cfg else []}


def _heroic_installed(heroic_cfg: Path, runner: str) -> dict[str, dict] | None:
    """app_name -> {install_path, install_size} from the runner's own record
    of what is installed, or None when that file can't be read (then the
    store cache's is_installed is all there is). Heroic never sets
    is_installed for GOG in gog_library.json, so for GOG this is the only
    source that is right."""
    path = {'gog': heroic_cfg / 'gog_store' / 'installed.json',
            'legendary': heroic_cfg / 'legendaryConfig' / 'legendary' / 'installed.json'
            }.get(runner)
    if path is None:
        return None
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None
    out = {}
    if runner == 'gog':
        rows = data.get('installed') if isinstance(data, dict) else None
        for r in rows if isinstance(rows, list) else ():
            if isinstance(r, dict) and r.get('appName'):
                out[str(r['appName'])] = r
    elif isinstance(data, dict):
        out = {k: v for k, v in data.items() if isinstance(v, dict)}
    return out


def heroic_store_games(heroic_cfg: Path | None, owned: bool = False) -> list[dict]:
    """Installed Epic (legendary) / GOG / Amazon (nile) games from Heroic's
    store caches, with Heroic's own play time. Heroic runs them. With
    `owned`, the rest of the account's library too (installed=False); for
    those, Heroic's launch URL asks to install the game."""
    if not heroic_cfg:
        return []
    try:
        stamps = json.loads((heroic_cfg / 'store' / 'timestamp.json').read_text(encoding='utf-8'))
    except (OSError, ValueError):
        stamps = {}
    queued = heroic_downloads(heroic_cfg) if owned else set()
    out = []
    for runner, fname in (('legendary', 'legendary_library.json'),
                          ('gog', 'gog_library.json'), ('nile', 'nile_library.json')):
        try:
            data = json.loads((heroic_cfg / 'store_cache' / fname).read_text(encoding='utf-8'))
        except (OSError, ValueError):
            continue
        lib = data.get('library', data.get('games', [])) if isinstance(data, dict) else data
        record = _heroic_installed(heroic_cfg, runner)
        for g in lib if isinstance(lib, list) else ():
            if not isinstance(g, dict):
                continue
            app = g.get('app_name')
            inst = g.get('install') or {}
            if not app or inst.get('is_dlc') or app.startswith('gog-redist'):
                continue
            if record is None:
                done = bool(g.get('is_installed'))
            else:
                done = app in record
                if done:
                    rec = record[app]
                    inst = {**inst, **({'install_path': rec['install_path']}
                                       if rec.get('install_path') else {}),
                            # legendary's is bytes; rows carry Heroic's text form
                            **({'install_size': rec['install_size']}
                               if isinstance(rec.get('install_size'), str) else {})}
            if not (done or owned):
                continue
            st = stamps.get(app) or {}
            out.append({
                'slug': f'heroic-{runner}-{app}',
                'source': 'heroic',
                'runner': runner,
                'app_name': app,
                'installed': done,
                **({} if done or app not in queued else {'installing': {'done': 0, 'total': 0}}),
                'display_name': g.get('title') or app,
                'install_dir': inst.get('install_path'),
                'disk_bytes': None,
                'install_size': inst.get('install_size'),
                'last_played': _iso_local(st.get('lastPlayed')),
                'playtime_minutes': _int(st.get('totalPlayed')),
                'cover_url': g.get('art_square') or g.get('art_cover'),
                'hero_url': g.get('art_cover'),
                'wide_url': g.get('art_cover'),
                'logo_url': g.get('art_logo'),
                'launcher': f'heroic://launch/{runner}/{app}',
                'install_url': f'heroic://launch/{runner}/{app}',
                'heroic': True,
            })
    return out


def _iso_local(ts: str | None) -> str | None:
    if not ts:
        return None
    try:
        return datetime.fromisoformat(str(ts).replace('Z', '+00:00')).astimezone() \
            .replace(tzinfo=None).isoformat(timespec='seconds')
    except ValueError:
        return None


def open_url(url: str) -> bool:
    """Hand a steam:// or heroic:// URL to its launcher, detached. False when
    nothing here can open it. See platform.open_url."""
    return platform.open_url(url)


def manifest_appids(steam_root: Path) -> set[int]:
    """Every appid with an app manifest in any library (games and tools,
    installed or mid-download) — i.e. everything Steam still owns on disk."""
    ids: set[int] = set()
    for lib in library_folders(steam_root):
        for acf in (lib / 'steamapps').glob('appmanifest_*.acf'):
            m = re.match(r'appmanifest_(\d+)\.acf$', acf.name)
            if m:
                ids.add(int(m.group(1)))
    return ids


def running() -> dict:
    """What's being played right now, from the process list (read-only, ~ms):
    Steam's reaper carries `SteamLaunch AppId=<id>` (Steam games and non-Steam
    shortcuts alike), Nexus's own launches run under `--track-session <slug>`,
    and any .exe names / paths seen let Heroic launches be matched too."""
    appids, slugs, exes, cmdlines = set(), set(), set(), []
    for p in platform.processes():
        args = p.cmdline
        if not args:
            continue
        cmd = ' '.join(args)
        m = re.search(r'SteamLaunch AppId=(\d+)', cmd)
        if m:
            appids.add(int(m.group(1)))
        m = re.search(r'--track-session (\S+)', cmd)
        if m:
            slugs.add(m.group(1))
        for tok in re.findall(r'[^\s"\'\\/]+\.exe\b', cmd, re.IGNORECASE):
            exes.add(tok.lower())
        # Whole arguments too: "Disco Elysium.exe" has a space the token
        # pattern above would cut it at.
        for arg in args:
            a = arg.strip()
            if a.lower().endswith('.exe'):
                exes.add(re.split(r'[\\/]', a)[-1].lower())
        if '.exe' in cmd.lower() or 'wine' in cmd.lower():
            cmdlines.append(cmd)
    steam_game = platform.steam_running_appid()         # Windows: no reaper to read
    if steam_game:
        appids.add(steam_game)
    exes -= {'steam.exe', 'explorer.exe', 'services.exe', 'winedevice.exe', 'plugplay.exe',
             'svchost.exe', 'rpcss.exe', 'tabtip.exe', 'conhost.exe', 'start.exe',
             'wineboot.exe', 'steamwebhelper.exe', 'rundll32.exe'}
    return {'appids': sorted(appids), 'slugs': sorted(slugs), 'exes': sorted(exes),
            'paths': cmdlines[:200]}


def in_dir_cmdline(install_dir: str, cmdlines: list[str]) -> bool:
    """Whether a command line runs something inside install_dir: the
    folder followed by a separator (so /games/Foo doesn't match
    /games/FooBar), Wine's Z:\\ form included."""
    def norm(s: str) -> str:                     # Windows paths ignore case
        return os.path.normcase(s).replace('\\', '/')
    d = norm(install_dir).rstrip('/') + '/'
    return any(d in norm(c) for c in cmdlines)


def match_running(games: list[dict], r: dict) -> set:
    """Slugs of the library games in steamlib.running()'s snapshot: Steam's
    reaper AppId (Steam games and repack shortcuts), Nexus's own session
    trackers, a repack's exe name, or a Heroic or Epic game's install folder."""
    appids, slugs, exes = set(r['appids']), set(r['slugs']), set(r['exes'])
    out = set()
    for g in games:
        src = g.get('source', 'nexus')
        if src == 'nexus':
            exe = (g.get('exe') or '').replace('\\', '/').rsplit('/', 1)[-1].lower()
            if g['slug'] in slugs or int(g.get('steam_appid') or 0) in appids \
                    or (exe and exe in exes):
                out.add(g['slug'])
        elif src == 'steam':
            if g.get('appid') in appids:
                out.add(g['slug'])
        elif src in ('heroic', 'epic', 'gog'):
            d = g.get('install_dir')
            if d and in_dir_cmdline(d, r['paths']):
                out.add(g['slug'])
    return out
