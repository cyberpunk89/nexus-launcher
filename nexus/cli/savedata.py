"""Save games: find them in a Wine prefix (or where the Ludusavi manifest
says, on Windows), back them up on uninstall and put them back."""

import json
import shutil
import sys
from datetime import datetime
from pathlib import Path
from typing import NamedTuple

from .common import atomic_write, SAVES_DIR, STEAM_ROOT


# Where Windows games (and the Steam-emu shims FitGirl repacks ship) put saves.
_SAVE_DIRS = (
    'drive_c/users/Public/Documents',
    'drive_c/users/steamuser/Documents',
    'drive_c/users/steamuser/AppData/Roaming',
    'drive_c/users/steamuser/AppData/Local',
    'drive_c/users/steamuser/AppData/LocalLow',     # Unity's persistentDataPath
    'drive_c/users/steamuser/Saved Games',
)


def find_prefix_savedata(prefix_root: Path) -> list[Path]:
    """Files under a prefix that look like save data. `prefix_root` is the
    compat-data dir (the one containing pfx/). Ignores the empty skeleton Wine
    creates in every prefix."""
    hits: list[Path] = []
    pfx = prefix_root / 'pfx'
    base = pfx if pfx.is_dir() else prefix_root
    for f in _iter_savedata(base):
        hits.append(f)
        if len(hits) >= 50:              # enough to prove the point
            return hits
    return hits


# Folders that hold many games' data (look one level deeper) or none at all.
# Steam-emulator folders (Steam/RUNE/<appid>) and engine folders
# (Godot/app_userdata/<game>) are containers too.
_SAVE_CONTAINERS = {'my games', 'saved games', 'savegames', 'documents', 'steam', 'rune',
                    'codex', 'cpy', 'empress', 'onlinefix', 'goldberg steamemu saves',
                    'godot', 'app_userdata'}
_SAVE_NOISE = {'microsoft', 'temp', 'd3dscache', 'nvidia', 'amd', 'mesa_shader_cache',
               'crashdumps', 'packages', 'connecteddevicesplatform', 'unrealengine',
               'cef', 'unity', 'openal', 'fontconfig', 'dxvk', 'vkd3d', 'mangohud',
               'nvidia corporation', 'fna3d', 'gameanalytics', 'crashreportclient',
               'squirreltemp'}
# Below a game's own folder: logs and crash reports, not progress.
_SAVE_NOISE_ANY = {'logs', 'crashes', 'crashreports', 'crash reports', 'temp', 'tmp'}
_SAVE_NOISE_EXT = {'.lnk', '.url', '.log', '.dmp', '.tmp'}


def _is_save_noise(rel: Path) -> bool:
    """`rel` is relative to one of _SAVE_DIRS. Caches, shader caches, Start
    Menu shortcuts, logs and crash dumps live there too, but aren't saves —
    counting them made every prefix "have save data" and swelled backups.
    Cache files sit beside real saves too (Unreal's `.upipelinecache` in
    Saved/, Godot's `.cache`), so a "cache" extension is noise as well."""
    ext = rel.suffix.lower()
    if rel.name.lower() == 'desktop.ini' or ext in _SAVE_NOISE_EXT or 'cache' in ext:
        return True
    dirs = [p.lower() for p in rel.parts[:-1]]
    if dirs and dirs[0] in _SAVE_NOISE:
        return True
    return any('cache' in d or d in _SAVE_NOISE_ANY for d in dirs)


def _scan_hits(base: Path):
    """_iter_savedata as (file, the save folder it was found under)."""
    for rel in _SAVE_DIRS:
        root = base / rel
        if not root.is_dir():
            continue
        for f in root.rglob('*'):
            if f.is_file() and not f.is_symlink() and not _is_save_noise(f.relative_to(root)):
                yield f, root


def _iter_savedata(base: Path):
    """Save-looking files under a prefix's drive (`base` holds drive_c)."""
    for rel in _SAVE_DIRS:
        root = base / rel
        if not root.is_dir():
            continue
        for f in root.rglob('*'):
            if f.is_file() and not f.is_symlink() and not _is_save_noise(f.relative_to(root)):
                yield f


def savedata_owners(prefix_root: Path, hits: list[Path], limit: int = 3) -> list[str]:
    """Best-effort "whose saves are these?" — the folder names right under the
    save locations (e.g. "Larian Studios", "Remedy"), so an unnamed prefix
    can be recognised before it is restored or trashed."""
    pfx = prefix_root / 'pfx'
    base = pfx if pfx.is_dir() else prefix_root
    owners: list[str] = []
    for f in hits:
        for rel in _SAVE_DIRS:
            try:
                parts = f.relative_to(base / rel).parts[:-1]
            except ValueError:
                continue
            while parts and parts[0].lower() in _SAVE_CONTAINERS:
                parts = parts[1:]
            if parts and parts[0].lower() not in _SAVE_NOISE:
                owner = f"Steam app {parts[0]}" if parts[0].isdigit() else parts[0]
                if owner not in owners:
                    owners.append(owner)
            break
        if len(owners) >= limit:
            break
    return owners


# A copy of the saves taken just before a restore overwrote them: kept, so the
# restore can be undone. Never "the latest" (a plain restore would undo the
# last one); it is in the list to choose from (save_backups).
PRE_RESTORE = '-before-restore'


def _unique_dir(parent: Path, name: str, suffix: str = '') -> Path:
    """parent/name+suffix, or name-N+suffix past every backup already named
    for this second (two backups in the same second must not merge into one,
    and a pruned name is never reused: the new one has to sort newest)."""
    taken = [backup_order(c)[1] for c in parent.iterdir()
             if c.is_dir() and backup_order(c)[0] == name] if parent.is_dir() else []
    d = parent / (name + suffix)
    if not taken and not d.exists():
        return d
    n = max(taken, default=1) + 1
    while (d := parent / f"{name}-{n}{suffix}").exists():
        n += 1
    return d


def backup_prefix_saves(slug: str, game_dir: Path,
                        suffix: str = '') -> tuple[Path, int, list[Path]] | None:
    """Copy known save-data directories out of game_dir/pfx into a timestamped
    backup under SAVES_DIR/<slug>/, so an uninstalled game's saves survive and
    can be reinjected into a future reinstall (see restore_prefix_saves).
    Returns (backup_dir, file_count, files_that_failed), or None if no save
    data was found."""
    pfx = game_dir / 'pfx'
    base = pfx if pfx.is_dir() else game_dir
    if not base.is_dir():
        return None
    ts = datetime.now().strftime('%Y%m%d-%H%M%S')
    dest_root = _unique_dir(SAVES_DIR / slug, ts, suffix)
    count, failed = 0, []
    for f in _iter_savedata(base):
        dest = dest_root / f.relative_to(base)
        try:
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(f, dest)
            count += 1
        except OSError:
            failed.append(f)
    if count == 0 and not failed:
        shutil.rmtree(dest_root, ignore_errors=True)
        return None
    return dest_root, count, failed


# Automatic backups (w-247): taken after a session whose saves changed,
# named <timestamp>-auto; the newest AUTO_KEEP per game are kept, and a few
# older ones (autos_to_keep): three bad sessions in one evening mustn't push
# out the last good save (w-293). The rest go on their own. A backup made by
# hand is never pruned.
AUTO = '-auto'
AUTO_KEEP = 3
AUTO_WEEKS = 2
AUTO_STATE = '.last-backup.json'      # beside the backup folders: never restored


def _union_hits(entry: list, base: Path, folders, system: str,
                scan_pfx: Path | None = None) -> list[tuple[Path, Path]]:
    """(file, root) for what the index names plus, for a Wine-prefix game,
    what the prefix scan finds: an index that knows the game never hides a
    save the scan would have kept. Each file once, the index's first."""
    from nexus import saves
    hits = saves.resolve(entry, base, folders, noise=_is_save_noise, system=system)
    if scan_pfx is not None and scan_pfx.is_dir():
        seen = {f for f, _r in hits}
        hits += [(f, r) for f, r in _scan_hits(scan_pfx) if f not in seen]
    return hits


def save_files(game_dir: Path, entry: list | None = None, folders: dict | None = None,
               system: str = 'windows', scan_pfx: Path | None = None) -> list[Path]:
    """The save files a backup of this game would copy now: from the Wine
    prefix (backup_prefix_saves' scan), or where the Ludusavi `entry` says
    (backup_manifest_saves' resolve)."""
    if entry is not None:
        return [f for f, _root in _union_hits(entry, game_dir, folders, system, scan_pfx)]
    pfx = game_dir / 'pfx'
    base = pfx if pfx.is_dir() else game_dir
    return list(_iter_savedata(base)) if base.is_dir() else []


def saves_fingerprint(files) -> list:
    """What decides "the saves changed": each file's path, size and
    modification time (whole seconds, as copy2 keeps them)."""
    out = []
    for f in files:
        try:
            st = f.stat()
        except OSError:
            continue
        out.append([str(f), st.st_size, int(st.st_mtime)])
    return sorted(out)


def last_fingerprint(slug: str) -> list | None:
    try:
        data = json.loads((SAVES_DIR / slug / AUTO_STATE).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None
    fp = data.get('fingerprint') if isinstance(data, dict) else None
    return fp if isinstance(fp, list) else None


def remember_fingerprint(slug: str, fingerprint: list) -> None:
    """Kept after every complete backup, by hand or automatic."""
    try:
        atomic_write(SAVES_DIR / slug / AUTO_STATE, json.dumps({'fingerprint': fingerprint}))
    except OSError:
        pass                              # the next session just backs up again


def backup_order(d: Path) -> tuple:
    """Sort key, oldest first: the timestamp, then _unique_dir's -2, -3 for
    backups taken in the same second (by name alone "TS-2" sorts before "TS")."""
    name = d.name
    for tail in (PRE_RESTORE, AUTO):
        if name.endswith(tail):
            name = name[:-len(tail)]
    parts = name.split('-')
    if len(parts) >= 3 and parts[-1].isdigit():
        return '-'.join(parts[:-1]), int(parts[-1])
    return name, 1


def backup_time(d: Path) -> datetime | None:
    """When a backup was taken, from its name; None for a name of another form."""
    try:
        return datetime.strptime(backup_order(d)[0], '%Y%m%d-%H%M%S')
    except ValueError:
        return None


def autos_to_keep(autos: list[Path], keep: int = AUTO_KEEP,
                  weeks: int = AUTO_WEEKS) -> list[Path]:
    """Of the automatic backups, newest first: the newest `keep`, the last one
    of the day played before the newest one's, and the last one of each of the
    `weeks` weeks played before it. One whose name holds no time is kept."""
    timed = [(d, t) for d in autos if (t := backup_time(d))]
    stay = set(autos) - {d for d, _t in timed[keep:]}
    top, day, seen = timed[0][1] if timed else None, None, set()
    for d, t in timed:
        if day is None and t.date() < top.date():
            day = d
            stay.add(d)
        week = t.isocalendar()[:2]
        if week < top.isocalendar()[:2] and week not in seen and len(seen) < weeks:
            seen.add(week)
            stay.add(d)
    return [d for d in autos if d in stay]


def prune_auto_backups(slug: str, keep: int = AUTO_KEEP) -> list[Path]:
    """Delete the automatic backups autos_to_keep doesn't name; -> what went."""
    slug_dir = SAVES_DIR / slug
    if not slug_dir.is_dir():
        return []
    autos = sorted((d for d in slug_dir.iterdir() if d.is_dir() and d.name.endswith(AUTO)),
                   key=backup_order, reverse=True)
    stay, gone = autos_to_keep(autos, keep), []
    for d in autos:
        if d in stay:
            continue
        shutil.rmtree(d, ignore_errors=True)
        if not d.exists():
            gone.append(d)
    return gone


def save_backups(slug: str) -> list[dict]:
    """Every save backup of a game, newest first, to choose one from: {name,
    when (ISO), kind 'auto'|'manual'|'before-restore', files, size}. Folders
    with nothing in them are left out."""
    slug_dir = SAVES_DIR / slug
    if not slug_dir.is_dir():
        return []
    out = []
    for d in sorted((d for d in slug_dir.iterdir() if d.is_dir()),
                    key=backup_order, reverse=True):
        files = size = 0
        for f in d.rglob('*'):
            try:
                if f.is_file() and f != d / SAVE_FILES_MAP:
                    size += f.stat().st_size
                    files += 1
            except OSError:
                continue
        if files:
            t = backup_time(d)
            out.append({'name': d.name, 'when': t.isoformat() if t else None,
                        'kind': 'auto' if d.name.endswith(AUTO) else
                        'before-restore' if d.name.endswith(PRE_RESTORE) else 'manual',
                        'files': files, 'size': size})
    return out


def find_save_backup(slug: str, name: str) -> Path | None:
    """The backup called `name`: only ever a folder that is listed there."""
    slug_dir = SAVES_DIR / slug
    if not slug_dir.is_dir():
        return None
    return next((d for d in slug_dir.iterdir() if d.name == name and d.is_dir()), None)


def latest_save_backup(slug: str) -> Path | None:
    """Most recent save backup dir for `slug`, if any."""
    slug_dir = SAVES_DIR / slug
    if not slug_dir.is_dir():
        return None
    backups = sorted((d for d in slug_dir.iterdir()
                      if d.is_dir() and not d.name.endswith(PRE_RESTORE)),
                     key=backup_order, reverse=True)
    return backups[0] if backups else None


def restore_prefix_saves(slug: str, wine_prefix: Path,
                         backup: Path | None = None) -> tuple[int, list[Path]] | None:
    """Copy a save backup for `slug` (`backup`, else the most recent) back into
    wine_prefix (game_dir/pfx), so a reinstall picks up where the old one left
    off. Returns (files_restored, files_that_failed), or None if there's no
    backup."""
    latest = backup or latest_save_backup(slug)
    if not latest:
        return None
    count, failed = 0, []
    for f in latest.rglob('*'):
        if not f.is_file():
            continue
        dest = wine_prefix / f.relative_to(latest)
        try:
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(f, dest)
            count += 1
        except OSError:
            failed.append(f.relative_to(latest))
    return count, failed


# A manifest backup's map of each copied file to where it came from.
SAVE_FILES_MAP = 'files.json'


def _places(folders: dict | None, base) -> dict | None:
    """The placeholder -> folder map a backup records its files against (and a
    restore expands them with): the game's folders plus <base>. None when the
    caller gave no folders (a native Windows install: absolute paths)."""
    if folders is None:
        return None
    return {**folders, **({'<base>': str(base)} if base else {})}


def _relative_form(f: Path, places: dict) -> list | None:
    """[placeholder, path below it] for the deepest folder in `places` that
    holds `f`; None when none does."""
    best = None
    for ph, root in places.items():
        try:
            rel = f.relative_to(root)
        except ValueError:
            continue
        if best is None or len(root) > len(best[1]):
            best = (ph, root, rel)
    return [best[0], best[2].as_posix()] if best else None


def backup_manifest_saves(slug: str, game_dir: Path, entry: list,
                          folders: dict[str, str] | None = None,
                          suffix: str = '', system: str = 'windows',
                          scan_pfx: Path | None = None) -> tuple[Path, int, list[Path]] | None:
    """backup_prefix_saves for a game found through its Ludusavi manifest
    `entry` (see nexus.saves): a native Windows install, a Wine-prefix game
    or a native Linux one. Copies the files into SAVES_DIR/<slug>/<timestamp>/
    with files.json mapping each copy to its original path. Given `folders`
    (placeholders -> this game's folders) the map also records each file as
    placeholder + relative path, so a restore after the game moved or was
    reinstalled lands in its new folders. `game_dir` is <base>, the install
    folder. `scan_pfx`: a Wine prefix whose scan joins the index's files.
    Same return as backup_prefix_saves."""
    hits = _union_hits(entry, game_dir, folders, system, scan_pfx)
    if not hits:
        return None
    ts = datetime.now().strftime('%Y%m%d-%H%M%S')
    dest_root = _unique_dir(SAVES_DIR / slug, ts, suffix)
    places = _places(folders, game_dir)
    # One numbered folder per save location keeps two locations' same-named files apart.
    roots = list(dict.fromkeys(root for _f, root in hits))
    mapping, failed = {}, []
    for f, root in hits:
        rel = Path(str(roots.index(root))) / f.relative_to(root)
        try:
            dest = dest_root / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(f, dest)
            where = _relative_form(f, places) if places else None
            mapping[rel.as_posix()] = {'path': str(f), 'rel': where} if where else str(f)
        except OSError:
            failed.append(f)
    dest_root.mkdir(parents=True, exist_ok=True)
    atomic_write(dest_root / SAVE_FILES_MAP, json.dumps(mapping, indent=1))
    return dest_root, len(mapping), failed


def restore_manifest_saves(slug: str, folders: dict[str, str] | None = None,
                           base=None, kept: set | None = None,
                           backup: Path | None = None) -> tuple[int, list[Path]] | None:
    """Put a backup_manifest_saves backup for `slug` back: `backup`, else the
    latest one. Where the backup recorded a file as placeholder + path and `folders` (and `base`,
    the install folder) can fill the placeholder in, it goes to that place in
    the game's folders now; otherwise to the absolute path files.json holds
    (the only form older backups have). `kept`: the files the caller's own
    PRE_RESTORE copy already holds; any other existing file about to be
    overwritten with different content is copied to a PRE_RESTORE folder of
    its own first, and left alone (as failed) if that copy fails. Same return
    as restore_prefix_saves; None also when that backup isn't a
    manifest one."""
    latest = backup or latest_save_backup(slug)
    if not latest:
        return None
    try:
        mapping = json.loads((latest / SAVE_FILES_MAP).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None
    places = _places(folders, base)
    kept = kept or set()
    guard: Path | None = None
    guarded: dict[str, str] = {}
    count, failed = 0, []
    for rel, original in mapping.items():
        path, where = ((original, None) if isinstance(original, str)
                       else (original.get('path'), original.get('rel')))
        try:
            dest = Path(path)
            if places and isinstance(where, list) and len(where) == 2 and where[0] in places:
                sub = Path(where[1])
                if sub.is_absolute() or '..' in sub.parts:
                    raise OSError("odd path in files.json")
                dest = Path(places[where[0]]) / sub
            if dest.is_file() and dest not in kept and not _same_bytes(dest, latest / rel):
                if guard is None:
                    guard = _unique_dir(SAVES_DIR / slug, datetime.now().strftime('%Y%m%d-%H%M%S'),
                                        PRE_RESTORE)
                keep_as = Path(str(len(guarded))) / dest.name
                (guard / keep_as).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(dest, guard / keep_as)
                guarded[keep_as.as_posix()] = str(dest)
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(latest / rel, dest)
            count += 1
        except (OSError, TypeError):
            failed.append(Path(rel))
    if guard is not None and guarded:
        try:
            atomic_write(guard / SAVE_FILES_MAP, json.dumps(guarded, indent=1))
        except OSError:
            pass
    return count, failed


def _same_bytes(a: Path, b: Path) -> bool:
    import filecmp
    try:
        return filecmp.cmp(a, b, shallow=False)
    except OSError:
        return False


# What a game outside the manifest gets, rather than a guess at its saves.
NO_SAVE_PATHS = "Nexus doesn't know where this game keeps its saves"


_LOAD = object()


def manifest_save_entry(entry: dict, index=_LOAD,
                        system: str = 'windows') -> tuple[list | None, str]:
    """The Ludusavi manifest's save paths for a registry entry (a native
    Windows or Linux install, or a Wine-prefix game), matched by store appid,
    else by name; (None, why) when
    there are none to use. `index`: a save index already loaded (or None
    when it couldn't be), so a run over many games loads it once."""
    from nexus import compat, saves
    idx = saves.load_index() if index is _LOAD else index
    if idx is None:
        return None, "Nexus couldn't load its list of save locations (offline?)"
    appid = compat.store_appid(entry)
    sid = entry.get('steam_appid')               # a shortcut's own id is never a store's
    if appid is None and str(sid or '').isdigit() and 0 < int(sid) < 0x80000000:
        appid = int(sid)
    title = saves.find_game(idx, appid, entry.get('display_name') or entry.get('slug') or '')
    files = (idx.get('games') or {}).get(title) if title else None
    files = [f for f in files or () if not f[1] or system in f[1]]   # only this system's paths
    return (files, '') if files else (None, NO_SAVE_PATHS)


class SaveSource(NamedTuple):
    """Where one game's saves are, whatever kind of game it is (save_source).
    kind: 'manifest' (the Ludusavi index says where: base + folders + system),
    'prefix' (the old scan of the Wine prefix `prefix`), None (unknown: `why`).
    `entry` is the index's save paths even when kind is 'prefix', so a restore
    of a manifest backup still knows the game's folders."""
    kind: str | None
    prefix: Path | None = None        # the registry's wine_prefix / compatdata dir (backup_prefix_saves)
    pfx: Path | None = None           # the folder holding drive_c
    base: Path | None = None          # <base>: the install folder
    folders: dict | None = None       # placeholder -> folder (None: this Windows user's own)
    system: str = 'windows'
    entry: list | None = None
    why: str = ''


def _install_folder(entry: dict, pfx: Path | None = None) -> Path | None:
    """The folder a game is installed in: inside a prefix its top folder under
    drive_c (the exe may sit in bin/), else install_dir, else the exe's folder."""
    if pfx is not None and entry.get('exe'):
        from .repack import existing_install_root
        root = existing_install_root(entry['exe'], pfx)
        if root is not None:
            return root
    if entry.get('install_dir'):
        return Path(entry['install_dir'])
    return Path(entry['exe']).parent if entry.get('exe') else None


def _prefix_source(entry: dict, prefix: Path, base: Path | None, index) -> SaveSource:
    """A Wine-prefix game (Nexus's own or a Steam compatdata one): when the
    index knows the game, its paths mapped into the prefix plus the scan of
    the prefix's user folders (nothing the scan finds is dropped); when it
    doesn't, the scan alone, as a plain mirror of the prefix."""
    from nexus import saves
    pfx = prefix / 'pfx' if (prefix / 'pfx').is_dir() else prefix
    folders = saves.prefix_folders(pfx)
    save_entry, why = manifest_save_entry(entry, index=index)
    base = base or pfx                  # no known install folder: <base> matches nothing
    return SaveSource('manifest' if save_entry is not None else 'prefix', prefix, pfx, base,
                      folders, 'windows', save_entry, why)


def save_source(entry: dict, index=_LOAD, owned_dir: Path | None = None) -> SaveSource | None:
    """Where a registry game keeps its saves, for any kind of game; None for
    one Nexus can't back up (no prefix, not native, not Windows). Windows:
    the manifest says (kind None when it doesn't know the game). A Wine
    prefix: the manifest mapped into the prefix, else the scan. A native
    Linux game: the manifest's Linux paths on the real home, else unknown.
    `index`: a save index already loaded; `owned_dir`: the folder Nexus made
    for the game (uninstall's), which stands in for the prefix's or the
    install folder."""
    from nexus import saves
    if entry.get('platform') == 'windows':
        save_entry, why = manifest_save_entry(entry, index=index)
        base = owned_dir or _install_folder(entry)
        return SaveSource('manifest' if save_entry is not None else None, None, None,
                          base, None, 'windows', save_entry, why)
    if entry.get('wine_prefix'):
        prefix = Path(owned_dir or entry['wine_prefix'])
        pfx = prefix / 'pfx' if (prefix / 'pfx').is_dir() else prefix
        return _prefix_source(entry, prefix, _install_folder(entry, pfx), index)
    if entry.get('platform') == 'linux':                    # native (w-209)
        save_entry, why = manifest_save_entry(entry, index=index, system='linux')
        return SaveSource('manifest' if save_entry is not None else None, None, None,
                          owned_dir or _install_folder(entry), saves.linux_folders(), 'linux',
                          save_entry, why)
    return None


def steam_save_source(appid, index=_LOAD, steam_root: Path | None = None) -> SaveSource | None:
    """save_source for an installed Steam game (`steam-<appid>`): a Proton
    game's saves are in steamapps/compatdata/<appid>/pfx, a native one's in
    the real home. None when Steam has no such game installed."""
    from nexus import saves, steamlib
    app = steamlib.installed_app(steam_root or STEAM_ROOT, int(appid))
    if app is None:
        return None
    entry = {'steam_appid': app['appid'], 'display_name': app['name']}
    base = Path(app['install_dir']) if app['install_dir'] else None
    compat = Path(app['compatdata'])
    if (compat / 'pfx').is_dir():
        return _prefix_source(entry, compat, base, index)
    save_entry, why = manifest_save_entry(entry, index=index, system='linux')
    return SaveSource('manifest' if save_entry is not None else None, None, None, base,
                      saves.linux_folders(), 'linux', save_entry, why)


def _scan_of(src: SaveSource) -> Path | None:
    """The Wine prefix whose scan joins the index's files (a prefix game)."""
    return src.pfx if src.prefix is not None else None


def source_files(src: SaveSource) -> list[Path]:
    """The save files a backup of `src` would copy now."""
    if src.kind == 'manifest':
        return save_files(src.base, src.entry, src.folders, src.system, _scan_of(src))
    if src.kind == 'prefix':
        return save_files(src.prefix)
    return []


def backup_source(slug: str, src: SaveSource, suffix: str = ''):
    """Back up `src`'s saves (backup_manifest_saves or backup_prefix_saves'
    return); None when there is nothing to copy or the game is unknown."""
    if src.kind == 'manifest':
        return backup_manifest_saves(slug, src.base, src.entry, src.folders, suffix, src.system,
                                     _scan_of(src))
    if src.kind == 'prefix':
        return backup_prefix_saves(slug, src.prefix, suffix=suffix)
    return None


def is_manifest_backup(backup: Path) -> bool:
    """True for a backup_manifest_saves backup (restore_manifest_saves can put
    it back), False for one copied out of a Wine prefix."""
    return (backup / SAVE_FILES_MAP).is_file()


def _report_failed_copies(failed: list[Path], what: str) -> None:
    print(f"  [!] {len(failed)} {what} could not be copied, e.g.:", file=sys.stderr)
    for f in failed[:5]:
        print(f"      {f}", file=sys.stderr)
