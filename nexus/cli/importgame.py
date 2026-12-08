"""Adding any Windows game, not only a FitGirl repack (`--import PATH`): a
GOG-style offline installer (run silently when it's an Inno Setup one, else
with its own window) or a folder that already holds the game (copied in —
reflinked where the filesystem can). Either way the game gets the same
place as a repack: its own folder and prefix under the install base,
launch.sh, Steam / Heroic / app-menu entries, the registry (local = true,
so the repack-only features leave it alone) — and it can be uninstalled.

None of FitGirl's steps apply: no MD5 check, no repack safety allowlist
(its scan only knows FitGirl's layout), no redist skipping."""

import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path

from nexus import features, platform, tools
from nexus.sources import gog
from nexus.installers import identify, is_gog_galaxy_stub, silent_args, UNVERIFIED_SILENT

from . import unpack
from .common import log, LOG_DIR, Logger, make_slug, use_logger, win_path

_GOG_NAME = re.compile(r'^setup_(.+?)(?:_v?\d[\w.]*)?(?:_\(\d+bit\))?(?:_\(\d+\))*$',
                       re.IGNORECASE)


def guess_name(path: Path) -> str:
    """A display name from an installer or folder: the installer's own
    ProductName when it has one, else the file/folder name tidied up
    (GOG's setup_<name>_<version>_(64bit)_(<build>).exe included)."""
    if path.is_file():
        name = setup_product_name(path)
        if name and name.strip() and 'setup' not in name.lower():
            return name.strip()
        stem = path.stem
        m = _GOG_NAME.match(stem)
        if m:
            stem = m.group(1)
    else:
        stem = path.name
    stem = re.sub(r'[_.]+', ' ', stem).strip()
    stem = clean_repack_name(stem)[0] or stem
    return stem[:1].upper() + stem[1:] if stem.islower() else stem


def import_source(args) -> tuple[Path, bool]:
    """--import's path, resolved, and whether it is an installer (else a
    folder); exits with an error for anything else. Symlinks are followed
    first, so a missing .bin is looked up beside the resolved target."""
    src = Path(args.import_path).expanduser()
    try:
        src = src.resolve()
    except OSError:
        pass
    is_installer = src.is_file() and src.suffix.lower() in ('.exe', '.msi')
    if not (is_installer or src.is_dir()):
        print(f"Error: {src} is neither a Windows installer (.exe/.msi) nor a folder",
              file=sys.stderr)
        sys.exit(1)
    if is_installer and is_gog_galaxy_stub(src):
        print(f"Error: {src.name} is GOG's Galaxy downloader, not the game. Import the "
              "offline installer instead (setup_<name>_<version>.exe, from the game's "
              "page in your GOG library under \"Download offline backup game installers\"), "
              "or install it from GOG in Heroic.", file=sys.stderr)
        sys.exit(1)
    if is_installer:
        missing = identify(src).missing_parts
        if missing:
            print(f"Error: {src.name} keeps its game data in separate files, and "
                  f"needs `{missing[0]}` beside it"
                  + (f" (and {len(missing) - 1} more)" if len(missing) > 1 else "")
                  + ". Put every part of the download in the same folder as the "
                  "installer, then import it again.", file=sys.stderr)
            sys.exit(1)
    return src, is_installer


def _play_exe(target: Path, gog_id: str | None) -> Path | None:
    """The program goggame-<id>.info names as the game's primary task, when
    the install left one that exists (GOG installers, either way of installing)."""
    task = gog._play_task(str(target), gog_id) if gog_id else None
    exe = Path(task['exe']) if task else None
    return exe if exe is not None and exe.is_file() else None


def cmd_import(args, install_base: Path) -> None:
    if not features.has('proton'):          # Windows: no prefix to set up
        return cmd_import_win(args, install_base)
    src, is_installer = import_source(args)
    display_name = args.name or guess_name(src)
    slug = make_slug(display_name)
    game_dir = install_base / slug
    wine_prefix = game_dir / 'pfx'
    if game_dir.exists() or registry_get(slug):
        print(f"Error: '{slug}' already exists ({game_dir}). Pick another name with --name.",
              file=sys.stderr)
        sys.exit(1)
    if src.is_dir():
        try:
            inside = src.resolve().is_relative_to(install_base.resolve())
        except OSError:
            inside = False
        if inside:
            print("Error: that folder is inside the install folder already — use "
                  "--reindex / Add existing games instead.", file=sys.stderr)
            sys.exit(1)

    log_path = (LOG_DIR / f"{slug}-{datetime.now():%Y%m%d-%H%M%S}.log"
                if args.log or args.debug else None)
    use_logger(Logger(log_path))
    log.section("Adding a game")
    log.print(f"  Game:        {display_name}")
    log.print(f"  Slug:        {slug}")
    log.print(f"  From:        {src} ({'installer' if is_installer else 'folder'})")
    log.print(f"  Wine prefix: {wine_prefix}")
    if args.clamav:
        from nexus import safety
        # Programs only, and a bounded number: a scan, not a full audit.
        files = [src] if src.is_file() else [
            p for p in src.rglob('*') if p.suffix.lower() in ('.exe', '.dll', '.msi')
            and p.is_file() and p.stat().st_size < 64 << 20][:2000]
        r = safety.clamscan(files)
        if r.get('infected'):
            log.print(f"  [!] ClamAV: {', '.join(map(str, r['infected'][:3]))} — not adding it.")
            sys.exit(2)
        log.print("  ClamAV: " + ("nothing found" if r.get('available', True) else
                                  "not installed — not scanned"))

    if make_game_dir(game_dir):
        log.print("  Filesystem: a btrfs subvolume (snapshots can undo updates)")
    write_incomplete_marker(game_dir, {'name': display_name, 'slug': slug,
                                       'import': str(src),
                                       'started': datetime.now().isoformat(timespec='seconds')})
    log.print("\n[1/3] Setting up the prefix...")
    pfx = prepare_prefix(game_dir, debug=args.debug)
    runner, proton, env = pfx.runner, pfx.proton, pfx.env
    target = silent_target(wine_prefix, slug)

    if is_installer:
        info = identify(src)
        is_msi = src.suffix.lower() == '.msi'
        extra = [] if args.interactive else silent_args(info, win_path(target, wine_prefix))
        if extra and is_msi != (info.kind == 'msi'):
            extra = None                 # a name that disagrees with its bytes: use the window

        def run_setup(switches):
            exe, exe_args = ((Path('msiexec'), ['/i', str(src), *switches]) if is_msi
                             else (src, switches))
            with browser_muted(wine_prefix, env, runner, proton):
                return run_installer(exe, exe_args, prefix=wine_prefix, env=env, runner=runner,
                                     proton=proton,
                                     overrides=f'{CONSOLE_HOST}=d' if switches else None,
                                     name=src.name)
        mode = getattr(args, 'unpack', None)
        if mode not in ('run', 'extract'):
            mode = load_config().get('install_unpack', 'run')
        if args.interactive:
            mode = 'run'                 # asked for the window
        tool = tools.innoextract() if mode == 'extract' else None
        method, why = unpack.choose(info, mode, tool)
        unpacked = False
        if method == 'extract':
            log.print(f"\n[2/3] Unpacking {src.name} (no installer window)...")
            out = unpack.install(src, info, target=target, game_dir=game_dir, pfx=pfx,
                                 mode=mode, lang=platform.ui_language() or 'en', tool=tool)
            unpacked = out.ok
        if not unpacked:
            log.print(f"\n[2/3] Running {src.name}"
                      + (f" silently ({info.kind.upper() if info.kind != 'inno' else 'Inno Setup'})"
                         if extra else " — follow its window") + "...")
            if mode == 'extract' and why:
                log.print(f"  Not unpacking it: {why}.")
            rc = run_setup(extra or [])
            log.print("  Installer closed." if rc == 0 else
                      f"  [!] The installer exited with code {rc}. Checking for the game anyway...")
    else:
        log.print(f"\n[2/3] Copying {src.name} into the prefix...")
        target.mkdir(parents=True, exist_ok=True)
        r = subprocess.run(['cp', '-a', '--reflink=auto', f"{src}/.", f"{target}/"],
                           capture_output=True, text=True)
        if r.returncode != 0:
            log.print(f"  [!] Copying failed: {r.stderr.strip()}")
            log.print(f"      Discard it with: nexus-cli --discard-incomplete {slug}")
            sys.exit(1)

    log.print("\n[3/3] Looking for the game's .exe...")
    cands = exe_candidates(target) or exe_candidates(wine_prefix / 'drive_c')
    play = _play_exe(target, info.gog_id) if is_installer else None
    if not cands and play:
        cands = [(play.stat().st_size, play)]
    if not cands and is_installer and extra and info.kind in UNVERIFIED_SILENT:
        log.print("  [!] The silent run left no game behind — running it again with its window.")
        run_setup([])
        cands = exe_candidates(target) or exe_candidates(wine_prefix / 'drive_c')
    if not cands:
        log.print("  [!] No game .exe found — nothing was added.")
        log.print(f"      Discard it with: nexus-cli --discard-incomplete {slug}")
        log.close()
        sys.exit(1)
    game_exe = play or cands[0][1]
    log.print(f"  Found: {game_exe.relative_to(wine_prefix)}")
    emit_event('exe-candidates', {'slug': slug, 'chosen': str(game_exe), 'candidates': [
        {'path': str(p), 'size': n} for n, p in cands[:3]]})
    done = _finish_install(args, slug=slug, display_name=display_name, game_dir=game_dir,
                           wine_prefix=wine_prefix, game_exe=game_exe,
                           install_base=install_base, runner=runner, proton=proton,
                           extra={'local': True, 'import_source': str(src)})
    emit_event('installed', {'slug': slug, 'name': display_name, 'source': str(src),
                             'repack_trashed': False, 'steam_pending': done['steam_pending']})
    log.section("Done!")
    log.print(f"  {display_name} is in your library. Launch script: {done['launch']}")
    log.close()


def wine_prefix_of(exe: Path) -> Path | None:
    """The Wine prefix an .exe sits in (the folder holding its drive_c), if any."""
    return next((d.parent for d in exe.parents if d.name == 'drive_c'), None)


def _exe_arg(raw: str) -> Path:
    exe = Path(raw).expanduser()
    try:
        exe = exe.resolve()
    except OSError:
        pass
    if not (exe.is_file() and exe.suffix.lower() == '.exe'):
        print(f"Error: {exe} isn't a Windows .exe", file=sys.stderr)
        sys.exit(1)
    return exe


def cmd_add_exe(args, install_base: Path) -> None:
    """--add-exe EXE: a game that's already installed (by a launcher Nexus
    doesn't support), added where it is: nothing is installed or copied, and
    uninstalling it from Nexus never touches its files. On Linux it gets a
    prefix of its own, or with --in-prefix runs in the Wine prefix it's in
    (another launcher's; Proton may update that prefix)."""
    exe = _exe_arg(args.add_exe)
    if not features.has('proton'):          # Windows: no prefix at all
        return cmd_add_exe_win(args, exe, install_base)
    display_name = args.name or guess_name(exe)
    slug = make_slug(display_name)
    game_dir = install_base / slug
    if game_dir.exists() or game_dir.is_symlink() or registry_get(slug):
        print(f"Error: '{slug}' already exists ({game_dir}). Pick another name with --name.",
              file=sys.stderr)
        sys.exit(1)
    theirs = wine_prefix_of(exe) if args.in_prefix else None
    if args.in_prefix and theirs is None:
        print(f"Error: {exe} isn't inside a Wine prefix (no drive_c above it); add it "
              f"without --in-prefix.", file=sys.stderr)
        sys.exit(1)
    add_in_place(args, exe, display_name, slug, install_base, theirs=theirs,
                 extra={'local': True, 'import_source': str(exe), 'added_exe': True})


def add_in_place(args, exe: Path, display_name: str, slug: str, install_base: Path, *,
                 theirs: 'Path | None' = None, proton: 'Path | None' = None,
                 extra: 'dict | None' = None) -> dict:
    """Register the game at `exe` where it is (the caller has checked that
    <install_base>/<slug> is free): Nexus's own folder holds launch.sh and a
    prefix, a new one or, with `theirs`, a link to the prefix the game is in
    (another launcher's), which uninstall unlinks and never deletes. `proton`
    keeps a Proton build the game already runs with; `extra` goes into the
    registry entry. -> _finish_install's result."""
    game_dir = install_base / slug
    wine_prefix = game_dir / 'pfx'
    use_logger(Logger(LOG_DIR / f"{slug}-{datetime.now():%Y%m%d-%H%M%S}.log"
                      if args.log or args.debug else None))
    log.section("Adding a game")
    log.print(f"  Game:        {display_name}")
    log.print(f"  Slug:        {slug}")
    log.print(f"  Exe:         {exe} (left where it is)")
    make_game_dir(game_dir)
    if theirs is not None:
        # Nexus's own pfx is a link to it, so launch.sh, Steam and Heroic
        # all use that prefix; uninstall removes the link, never the prefix.
        wine_prefix.symlink_to(theirs, target_is_directory=True)
        version = theirs.parent / 'version'
        if theirs.name == 'pfx' and version.is_file():
            # Proton keeps the version it set the prefix up with next to pfx/ (in
            # the compat folder). Nexus's compat folder is game_dir: with this link
            # (the same build is pinned) Proton sees an up-to-date prefix instead of
            # setting it up again; the link goes with the folder, the file stays.
            (game_dir / 'version').symlink_to(version)
        log.print(f"  Prefix:      {theirs} (the one it's in; Proton may update that prefix)")
    else:
        log.print(f"  Prefix:      {wine_prefix} (a new one)")
        write_incomplete_marker(game_dir, {'name': display_name, 'slug': slug,
                                           'import': str(exe),
                                           'started': datetime.now().isoformat(timespec='seconds')})
        log.print("\n[1/1] Setting up the prefix...")
    pfx = prepare_prefix(game_dir, debug=args.debug, proton=proton)
    done = _finish_install(args, slug=slug, display_name=display_name, game_dir=game_dir,
                           wine_prefix=wine_prefix, game_exe=exe, install_base=install_base,
                           runner=pfx.runner, proton=pfx.proton, extra=extra,
                           pin_proton=proton)
    emit_event('installed', {'slug': slug, 'name': display_name, 'source': str(exe),
                             'repack_trashed': False, 'steam_pending': done['steam_pending']})
    log.section("Done!")
    log.print(f"  {display_name} is in your library. Launch script: {done['launch']}")
    log.close()
    return done


# Siblings, imported last: they import this module too, and every use
# below is inside a function, so the cycle resolves at call time.
from .common import emit_event  # noqa: E402
from .config import load_config  # noqa: E402
from .install import _finish_install  # noqa: E402
from .install_win import cmd_add_exe_win, cmd_import_win  # noqa: E402
from .registry import registry_get  # noqa: E402
from .repack import (clean_repack_name, CONSOLE_HOST, exe_candidates, inno_args, setup_product_name,
    silent_target, write_incomplete_marker)  # noqa: E402
from .runner import browser_muted, prepare_prefix, run_installer  # noqa: E402
from .snapshots import make_game_dir  # noqa: E402
