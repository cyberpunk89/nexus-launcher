"""Uninstall: remove a game Nexus installed, and only what it owns."""

import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

from nexus import pipeline, platform, saves
from nexus.sources import launcher_name

from .common import (APPLICATIONS_DIR, ARTWORK_DIR, LAUNCHERS_DIR, dir_size_bytes, drive_of,
    existing_ancestor, path_within, valid_slug)


def _rmtree_collect(path: Path) -> list[str]:
    """rmtree that keeps going past errors and returns the paths it couldn't
    remove (rmtree(ignore_errors=True) hides a partial delete)."""
    failed: list[str] = []
    def on_err(_func, p, _exc):
        failed.append(str(p))
    if sys.version_info >= (3, 12):
        shutil.rmtree(path, onexc=on_err)
    else:
        shutil.rmtree(path, onerror=on_err)
    return failed


def _owned_game_dir(entry: dict, install_base: Path, slug: str) -> Path | None:
    """The install directory this tool created for a game, i.e. the one it may
    delete: <install_base recorded at install time>/<slug>. An --add-steam game
    lives wherever the user put it, so nothing is owned."""
    if entry.get('source') == 'add-steam' or not valid_slug(slug):
        return None
    base = Path(entry.get('install_base') or install_base)
    d = base / slug
    if entry.get('adopted') and entry.get('platform') == 'windows':
        return None         # the Windows edition makes no folder for an adopted game (w-234)
    if entry.get('adopted'):
        # Another launcher's copy: if our folder is, holds or contains its
        # folder or program, nothing here is ours to delete.
        for theirs in (entry.get('install_dir'), entry.get('exe')):
            if theirs and (path_within(theirs, d) or path_within(d, theirs)):
                return None
    # Never anything but a direct child of the base: a symlinked game folder
    # pointing elsewhere is left alone.
    try:
        if d.is_symlink() or d.resolve().parent != base.resolve():
            return None
    except OSError:
        return None
    return d


def _owned_artwork_dir(entry: dict, slug: str) -> Path | None:
    """The artwork folder uninstall may delete: only one directly inside
    ARTWORK_DIR, whatever the registry entry says."""
    d = Path(entry.get('artwork_dir') or (ARTWORK_DIR / slug))
    try:
        if d.is_symlink() or d.resolve().parent != ARTWORK_DIR.resolve():
            return None
    except OSError:
        return None
    return d


UNINSTALL_TIMEOUT = 1800        # a big game's uninstaller can take a while
UNINSTALL_IDLE = 180            # ...but not this long with no CPU used at all
_POLL = 2


def _uninstaller_tree(unins: Path, first_pid, first_running: bool = True) -> list:
    """The uninstaller's processes now: the one we started (while it runs:
    its pid may be reused after), Inno's %TEMP% copy (its command line
    names this unins000.exe after /SECONDPHASE=, or its parent is the one
    we started) and everything they started."""
    want = str(unins).replace('/', '\\').lower()
    procs = list(platform.processes())
    tree = set()
    for p in procs:
        if (p.pid == first_pid and first_running) or p.ppid == first_pid:
            tree.add(p.pid)
            continue
        for a in p.cmdline or ():
            if a.upper().startswith('/SECONDPHASE='):
                if a.split('=', 1)[1].strip('"').replace('/', '\\').lower() == want:
                    tree.add(p.pid)
    grew = True
    while grew:
        more = {p.pid for p in procs if p.ppid in tree and p.pid not in tree}
        tree |= more
        grew = bool(more)
    return sorted(tree)


def _run_uninstaller(unins: Path) -> bool:
    """A Windows game's Inno uninstaller, silently, as administrator. Inno
    copies it to %TEMP% and runs the copy (/SECONDPHASE), so the process we
    start exits at once; the uninstall is over when unins000.exe itself is
    gone. It is also over when its processes are all gone, or have used no
    CPU for UNINSTALL_IDLE seconds (w-235: over ssh the second phase sat
    idle for good). What's left of the folder is removed then, but only
    once none of its processes is alive. False when the admin prompt was
    declined, or when it gave up on an uninstaller that still runs:
    nothing else is removed then, so the user can retry."""
    print(f"Running {unins.name} (Windows asks for admin)...")
    try:
        proc = platform.run_elevated(unins, ['/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART'],
                                     cwd=unins.parent)
    except platform.ElevationCancelled:
        print("Uninstall cancelled at the admin prompt. Nothing was removed.", file=sys.stderr)
        return False
    except OSError as e:
        print(f"  [!] Couldn't run {unins.name} ({e}); removing the folder instead.")
        return True
    start = time.monotonic()
    deadline = start + UNINSTALL_TIMEOUT
    used, idle_since, gone = None, start, 0
    why = None
    while unins.exists():
        now = time.monotonic()
        if now >= deadline:
            why = f"is still there after {UNINSTALL_TIMEOUT // 60} min"
            break
        first_running = proc.poll() is None
        tree = _uninstaller_tree(unins, getattr(proc, 'pid', None), first_running)
        if not tree and not first_running:
            gone += 1               # twice in a row: not just between its two phases
            if gone >= 2:
                why = "ended without removing itself"
                break
        else:
            gone = 0
        times = [platform.cpu_seconds(pid) for pid in tree]
        now_used = (tuple(tree), sum(t for t in times if t is not None))
        if (used is None or now_used != used or first_running
                or (tree and all(t is None for t in times))):
            used, idle_since = now_used, now     # working, or we can't tell
        elif now - idle_since >= UNINSTALL_IDLE:
            why = f"has done nothing for {UNINSTALL_IDLE // 60} min"
            break
        time.sleep(_POLL)
    if why and not why.startswith('ended') \
            and _uninstaller_tree(unins, getattr(proc, 'pid', None), proc.poll() is None):
        # Still alive (elevated): removing the folder now would race it.
        print(f"  [!] {unins.name} {why} and is still running, so nothing else was "
              f"removed. End it in Task Manager (an _iu*.tmp process), then uninstall "
              f"again.", file=sys.stderr)
        return False
    if why:
        print(f"  [!] {unins.name} {why}; removing the folder instead.")
    return True


def _remove_gog_keys(entry: dict) -> None:
    """A Nexus store install's GOG registry keys (w-236): GOG's script
    interpreter wrote HKLM\\...\\GOG.com\\Games\\<id> for the game, which
    outlives a folder-only removal and would show as an installed GOG game.
    Only keys of this game id whose path is this install's folder
    (sources.gog.install_keys), deleted behind one admin prompt; declined
    or failed, they stay and the log says so."""
    from nexus.sources import gog
    from . import install_win
    from .runner import Tool
    keys = gog.install_keys(entry.get('store_id'), entry.get('install_dir') or '')
    if not keys:
        return
    print("Removing GOG's registry entry for this game (Windows asks for admin)...")
    tools = []
    for k in keys:
        exe, *args = platform.reg_delete_command(k)
        tools.append(Tool("GOG registry entry " + k.split('\\')[-1], Path(exe), args))
    rcs = install_win.run_tools_elevated(tools)
    if rcs is None:
        print("  [i] The admin prompt was declined: GOG's registry entry was left; "
              "the GOG list skips it while the folder is gone.")
    elif any(rc != 0 for rc in rcs):
        print(f"  [!] Couldn't remove GOG's registry entry (exit {max(rcs)}); "
              f"the GOG list skips it while the folder is gone.")


def _save_lookup(entry: dict, owned_dir: Path, **index) -> tuple:
    """(state, hits, save source, why unknown) for a game's saves, for every
    kind of game (savedata.save_source): where the Ludusavi index says
    (nexus.saves) for a Windows install, a native Linux game, or a Wine-prefix
    game it knows (from the cached index only, never fetched); else the scan of the prefix. A game the index doesn't know,
    and that has no prefix to scan, is 'unknown'. `index=`: the save index,
    loaded once by the caller (manifest_save_entry)."""
    if entry.get('platform') != 'windows':      # no fetch here: the cached index, else the scan
        index = {'index': saves.cached_index()}
    src = save_source(entry, owned_dir=owned_dir, **index)
    if src is None:                         # nothing Nexus manages: the old look at the folder
        hits = find_prefix_savedata(owned_dir)
    elif src.kind is None:
        return 'unknown', [], None, src.why
    else:
        hits = source_files(src)
    return ('found' if hits else 'none'), hits, src, None


def saves_state(entry: dict, owned_dir: Path, **index) -> tuple[str, list]:
    """('found'|'none'|'unknown', the save files found) for an installed
    game's folder: what uninstall's --save-backup would back up."""
    return _save_lookup(entry, owned_dir, **index)[:2]


def _linked_prefix(entry: dict) -> bool:
    """The prefix is the other launcher's (a link); an adopted game with a
    prefix of its own (no usable Proton) is deleted like any other."""
    return bool(entry.get('wine_prefix')) and Path(entry['wine_prefix']).is_symlink()


def cmd_uninstall(install_base: Path, slug: str, yes: bool = False,
                  save_backup: bool = False, remove_snapshots: bool = False,
                  adopted_skip: bool = True) -> None:
    entry = registry_get(slug) or {}
    owned_dir = _owned_game_dir(entry, install_base, slug)
    if owned_dir is not None and not owned_dir.exists():
        owned_dir = None
    desktop = _desktop_path(slug)
    artwork_dir = _owned_artwork_dir(entry, slug)
    launcher = Path(entry['launcher']) if entry.get('launcher') else None

    if not entry and not owned_dir and not desktop.exists():
        print(f"Nothing found for slug '{slug}'")
        sys.exit(1)

    # Deleting the folder of a running game fails halfway (Windows) or pulls
    # files out from under it (Linux); the GUI checks too, the CLI is the gate.
    if entry and game_processes(entry):
        print(f"'{entry.get('display_name') or slug}' is running. Quit it and try again; "
              f"nothing was removed.", file=sys.stderr)
        sys.exit(2)

    # Steam must be closed to remove the shortcut. Check this BEFORE deleting
    # anything: deleting the prefix and registry entry while leaving the
    # shortcut, its compatdata symlink and forced-tool mapping behind strands
    # all three with nothing left that knows about them.
    has_shortcut = game_has_steam_shortcut(slug)
    if has_shortcut and steam_is_running():
        if yes:
            print("Steam is running, and this game has a Steam shortcut that can only be "
                  "removed while Steam is closed. Quit Steam and try again.",
                  file=sys.stderr)
            sys.exit(2)
        if not _wait_for_steam_closed():
            print("Aborted — nothing was removed (Steam is still running).")
            sys.exit(2)

    windows = entry.get('platform') == 'windows'
    save_src, save_hits = None, []
    # Windows looks only when it may back up (the manifest can be a download).
    if owned_dir and (not windows or save_backup or not yes):
        save_hits, save_src, why = _save_lookup(entry, owned_dir)[1:]
        if why:
            print(f"  {why}: nothing is backed up, and any saves in your user folder "
                  f"are left where they are.")

    # Snapshots hold copies of the saves, so they go only when asked; the
    # integrity baseline is only checksums and would be wrong for a reinstall.
    snaps = snapshot_dirs(entry, slug) if entry else []
    baseline = integrity_manifest_path(slug)

    print(f"About to remove '{slug}':")
    unins = Path(entry['uninstaller']) if windows and entry.get('uninstaller') else None
    if unins and unins.is_file():
        print(f"  - run its uninstaller: {unins} (asks for admin)")
    elif windows and owned_dir:
        print("  - no uninstaller found: the folder is removed instead")
    if owned_dir:
        print(f"  - install: {owned_dir}")
    if launcher and launcher.exists() and launcher.parent == LAUNCHERS_DIR:
        print(f"  - launcher: {launcher}")
    if desktop.exists():
        print(f"  - desktop: {desktop}")
    if artwork_dir and artwork_dir.exists():
        print(f"  - artwork: {artwork_dir}")
    if baseline.exists():
        print(f"  - integrity baseline: {baseline}")
    print("  - matching Steam shortcut + Heroic entry (if any)")
    print("  (install logs are kept)")

    do_backup = save_backup
    # Where the index says (Windows, native Linux): said so. A Wine prefix keeps its old wording.
    if save_hits and (windows or (save_src is not None and save_src.kind == 'manifest'
                                  and save_src.prefix is None)):
        print(f"  Found {len(save_hits)} save file(s) where this game keeps them.")
        if save_backup:
            print("  They will be backed up and offered back if you reinstall this game.")
        elif yes:
            print("  NOT backing them up (pass --save-backup to keep a copy).")
        else:
            try:
                ans = input("  Back them up before removing? [y/N] ").strip().lower()
            except (EOFError, KeyboardInterrupt):
                ans = 'n'
            do_backup = ans in ('y', 'yes')
    elif save_hits:
        if save_backup:
            print(f"  Found what looks like save data ({len(save_hits)}+ file(s)) — "
                  f"it will be backed up to ~/.local/share/nexus/saves/{slug}/ "
                  f"and offered back if you reinstall this game.")
        elif yes and entry.get('adopted') and _linked_prefix(entry):
            print(f"  Found what looks like save data ({len(save_hits)}+ file(s)) — "
                  f"NOT backing it up (pass --save-backup to copy it). The prefix is "
                  f"{launcher_name(entry['adopted'])}'s and stays as it is.")
        elif yes:
            print(f"  Found what looks like save data ({len(save_hits)}+ file(s)) — "
                  f"NOT backing it up (pass --save-backup to keep it). It will be deleted "
                  f"with the rest of the prefix.")
        else:
            print(f"  Found what looks like save data ({len(save_hits)}+ file(s)).")
            try:
                ans = input("  Back it up before removing? [y/N] ").strip().lower()
            except (EOFError, KeyboardInterrupt):
                ans = 'n'
            do_backup = ans in ('y', 'yes')

    drop_snaps = remove_snapshots
    if snaps:
        where = snaps[0].parent
        if remove_snapshots:
            print(f"  Its {len(snaps)} snapshot(s) in {where} will be deleted too, and the "
                  f"save copies in them with them.")
        elif yes:
            print(f"  Its {len(snaps)} snapshot(s) in {where} are kept (they hold copies of "
                  f"its saves); pass --remove-snapshots to delete them, or use Storage > "
                  f"Clean up later.")
        else:
            print(f"  It has {len(snaps)} snapshot(s) in {where}; they hold copies of its "
                  f"saves.")
            try:
                ans = input("  Delete them too? [y/N] ").strip().lower()
            except (EOFError, KeyboardInterrupt):
                ans = 'n'
            drop_snaps = ans in ('y', 'yes')

    if not yes:
        try:
            ans = input("Proceed? [y/N] ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            ans = 'n'
        if ans not in ('y', 'yes'):
            print("Aborted.")
            return

    if save_hits and do_backup:
        result = (backup_source(slug, save_src) if save_src is not None
                  else backup_prefix_saves(slug, owned_dir))
        if result and result[2]:
            _report_failed_copies(result[2], "save file(s)")
            print(f"  Aborting before deleting anything; the partial backup is in "
                  f"{result[0]}.", file=sys.stderr)
            sys.exit(1)
        if result:
            backup_dir, count, _ = result
            print(f"  Backed up {count} save file(s) to {backup_dir}")
        elif save_backup:
            print("  [!] Save backup found nothing to copy — aborting before deleting "
                  "anything.", file=sys.stderr)
            sys.exit(1)

    if unins and unins.is_file() and not _run_uninstaller(unins):
        sys.exit(1)

    if has_shortcut and not remove_steam_shortcut(slug, require_steam_closed=False):
        print("  [!] Could not remove the Steam shortcut — aborting before deleting "
              "anything else.", file=sys.stderr)
        sys.exit(1)
    if not entry.get('adopted'):         # an adopted copy isn't in Heroic's library by us
        remove_heroic_entry(slug, exe=entry.get('exe'))

    if desktop.exists():
        try:
            desktop.unlink()
        except OSError:
            pass
    # Only delete an external launcher (in LAUNCHERS_DIR); a game_dir/launch.sh
    # is removed with the prefix below.
    if launcher and launcher.exists() and launcher.parent == LAUNCHERS_DIR:
        try:
            launcher.unlink()
        except OSError:
            pass
    if artwork_dir and artwork_dir.exists():
        shutil.rmtree(artwork_dir, ignore_errors=True)
    if windows:                 # what the uninstaller left: to the Recycle Bin
        failed = []
        if owned_dir and owned_dir.exists():
            try:
                platform.trash(owned_dir)
            except OSError as e:
                failed = [f"{owned_dir} ({e})"]
    else:
        failed = _rmtree_collect(owned_dir) if owned_dir else []
    if shutil.which('update-desktop-database'):
        try:
            subprocess.run(['update-desktop-database', str(APPLICATIONS_DIR)],
                           capture_output=True, timeout=15)
        except (OSError, subprocess.TimeoutExpired):
            pass
    if failed:
        # Keep the registry entry so the game stays visible and can be retried.
        print(f"  [!] Could not delete {len(failed)} path(s) under {owned_dir}, e.g. "
              f"{failed[0]}", file=sys.stderr)
        print(f"Partially removed '{slug}' — fix the permissions and run --uninstall "
              f"again.", file=sys.stderr)
        sys.exit(1)
    if windows and entry.get('store') == 'gog':
        _remove_gog_keys(entry)
    try:
        baseline.unlink(missing_ok=True)
    except OSError as e:
        print(f"  [!] Could not delete the integrity baseline {baseline} ({e})",
              file=sys.stderr)
    if snaps and drop_snaps:
        left = [p for s in snaps for p in remove_game_dir(s)]
        if left:
            print(f"  [!] Could not delete {len(left)} path(s) of its snapshots, e.g. "
                  f"{left[0]}; Storage > Clean up lists them.", file=sys.stderr)
        else:
            try:
                snaps[0].parent.rmdir()
            except OSError:
                pass
            print(f"  Deleted {len(snaps)} snapshot(s).")
    unregister_game(slug)
    if adopted_skip and entry.get('adopted') and entry.get('store') and entry.get('store_id'):
        from .adopt import skip     # removed on purpose: the next sync doesn't bring it back
        skip(entry['store'], entry['store_id'])
    print(f"Removed '{slug}'.")


# Games Nexus didn't put in its own folder: removing them frees nothing
# (an import or --add-exe is only forgotten) or isn't ours to remove.
_NOT_OURS = ('scan', 'add-steam')


def make_room(install_base: Path, needs: list, keep: list = ()) -> dict:
    """Which games to remove so each (path, bytes) need fits (w-192): the
    library's own games on each short drive, with size, last played, saves
    state and why one can't go now ('in use' for the app's `keep` slugs,
    'steam' while Steam runs and the game has a shortcut), ranked by
    pipeline.room_plan. {'drives': [{drive, mount, path, free, need,
    picks, freed, uncovered, rows, of}]}; `of` lists the needs (by index)
    that landed on that drive."""
    want: dict = {}
    for i, (path, need) in enumerate(needs):
        where = existing_ancestor(Path(path).expanduser())
        d = drive_of(where)
        if d is None:
            continue
        w = want.setdefault(d['id'], {'drive': d['id'], 'mount': d['mount'],
                                      'path': str(where), 'need': 0, 'of': []})
        w['need'] += int(need)
        w['of'].append(i)
    keep = set(keep or ())
    steam_open = None
    index: dict = {}                # the save index, loaded once a run
    games = []
    for g in managed_entries(install_base) if want else ():
        slug = g['slug']
        if g.get('source') in _NOT_OURS or g.get('local'):
            continue
        owned = _owned_game_dir(g, install_base, slug)
        if owned is None or not owned.is_dir():
            continue
        # A game's drive is its install base's: a game folder can be a btrfs
        # subvolume with an st_dev of its own.
        d = drive_of(existing_ancestor(Path(g.get('install_base') or install_base)))
        if d is None or d['id'] not in want:
            continue
        blocked = 'in use' if slug in keep else None
        if not blocked and game_has_steam_shortcut(slug):
            if steam_open is None:
                steam_open = steam_is_running()
            if steam_open:
                blocked = 'steam'
        size = g.get('disk_bytes')
        if size is None:
            size = dir_size_bytes(owned)
        windows = g.get('platform') == 'windows'
        saves_of = None
        if not blocked:             # only what may be picked: the index can be a fetch
            if windows and 'index' not in index:
                index['index'] = saves.load_index()
            saves_of = saves_state(g, owned, **index)[0]
        # No uninstaller: the folder goes to the Recycle Bin and frees
        # nothing until the bin is emptied.
        unins = g.get('uninstaller')
        games.append({'slug': slug, 'title': g.get('display_name') or slug,
                      'drive': d['id'], 'bytes': size, 'last_played': g.get('last_played'),
                      'installed_at': g.get('repack_installed_at') or g.get('added_at'),
                      'saves': saves_of, 'blocked': blocked,
                      'trash': windows and not (unins and Path(unins).is_file())})
    out = []
    for plan in pipeline.room_plan(games, list(want.values())):
        w = want[plan['drive']]
        try:
            free = shutil.disk_usage(w['path']).free
        except OSError:
            free = None
        out.append({**plan, 'mount': w['mount'], 'path': w['path'], 'free': free,
                    'of': w['of']})
    return {'drives': out}


def cmd_make_room(install_base: Path, pairs: list, keep: str | None = None,
                  as_json: bool = False) -> None:
    """--make-room PATH=BYTES… [--keep SLUG,…]: see make_room()."""
    needs = []
    for pair in pairs or ():
        path, _, n = pair.rpartition('=')
        try:
            needs.append((path, int(n)))
        except ValueError:
            print(f"--make-room wants PATH=BYTES, not '{pair}'", file=sys.stderr)
            sys.exit(2)
    if isinstance(keep, str):
        keep = [k for k in keep.split(',') if valid_slug(k)]
    out = make_room(install_base, needs, keep or [])
    if as_json:
        print(json.dumps(out))
        return
    gb = lambda n: f"{(n or 0) / 1e9:.1f} GB"       # noqa: E731
    for d in out['drives']:
        print(f"{d['mount']}: needs {gb(d['need'])}, frees {gb(d['freed'])}"
              + (f", still short by {gb(d['uncovered'])}" if d['uncovered'] else ""))
        for r in d['rows']:
            mark = '*' if r['pick'] else ' '
            why = f"  ({r['why']})" if r['why'] else ''
            print(f"  {mark} {r['title']}  {gb(r['bytes'])}  last played "
                  f"{(r['last_played'] or 'never')[:10]}{why}")


# Siblings, imported last: they import this module too, and every use
# below is inside a function, so the cycle resolves at call time.
from .desktop import _desktop_path  # noqa: E402
from .heroic import remove_heroic_entry  # noqa: E402
from .integrity import integrity_manifest_path  # noqa: E402
from .manage import managed_entries  # noqa: E402
from .registry import registry_get, unregister_game  # noqa: E402
from .savedata import (_report_failed_copies, backup_prefix_saves, backup_source,
    find_prefix_savedata, save_source, source_files)  # noqa: E402
from .snapshots import remove_game_dir, snapshot_dirs  # noqa: E402
from .steam import _wait_for_steam_closed, steam_is_running  # noqa: E402
from .sunshine import game_has_steam_shortcut, game_processes, remove_steam_shortcut  # noqa: E402
