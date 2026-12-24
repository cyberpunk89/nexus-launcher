"""Installing a repack: the step-by-step flow behind `nexus-cli <repack dir>`."""

import re
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path

from .common import (ARTWORK_DIR, emit_event, existing_ancestor, log, LOG_DIR, STEAM_ROOT,
    win_path, WINE_ABORTS)


def _best_effort(what: str, fn, *a, **kw):
    """An integration after the game is installed (artwork, Steam, Heroic,
    the app menu): a failure there is reported, never fatal — the install
    still gets registered."""
    try:
        return fn(*a, **kw)
    except Exception as e:                 # noqa: BLE001
        log.print(f"  [!] {what} failed ({type(e).__name__}: {e}). The game is installed; "
                  f"add it again later from Nexus.")
        return None


def cmd_install(args, install_base: Path) -> None:
    """Install a repack: verify, prefix, setup.exe (silent unless
    --interactive), launch.sh, then register the game and add it to Steam,
    Heroic and the app menu. What nexus-cli does when no command flag is
    given (args.repack_dir is the repack folder). With --from-torrent the
    download's stages go to the downloads pipeline (InstallReport)."""
    with InstallReport(args.from_torrent) as report:
        _install(args, install_base, report)


@dataclass
class Prefix:
    """What a repack is installed with, and where its Windows lives. The
    game's folder is the Proton compat-data dir; the actual Wine prefix is
    <folder>/pfx (Proton always uses STEAM_COMPAT_DATA_PATH/pfx and ignores a
    separately-set WINEPREFIX). Setting WINEPREFIX to it keeps winetricks
    pointed at the SAME prefix the game installs into."""
    path: Path
    runner: str                 # umu | proton | wine
    proton: Path | None
    label: str
    env: dict


def _warn_bad_path(args, repack_dir: Path) -> None:
    """Characters that break Wine's internal shell path handling: say so, and
    ask (exit 0 on no)."""
    BAD_CHARS = set('&|;<>()^%!')
    bad = [c for c in BAD_CHARS if c in str(repack_dir)]
    if bad:
        chars = ' '.join(f'"{c}"' for c in bad)
        print(f"\n  [!] WARNING: The repack folder path contains {chars}")
        print(f"      Wine's installer shell interprets these as special characters")
        print(f"      and will likely crash at low progress %.")
        print(f"      Rename the folder to remove them before continuing.")
        print(f"      e.g.  mv \"{repack_dir}\" \"{str(repack_dir).translate(str.maketrans({'&': 'and', '|': '-', ';': '-'}))}\"")
        print()
        if not args.yes and not S.said_yes("  Continue anyway? [y/N] "):
            sys.exit(0)


def _warn_low_room(install_base: Path, repack_size: int) -> None:
    """Early, soft words about memory and disk space; S.check_room is the
    hard gate right before setup runs (memory can shift during verify)."""
    meminfo = read_meminfo()
    if meminfo:
        avail_mb = meminfo.get('MemAvailable', 0) // 1024
        if avail_mb < 3000:
            print(f"\n  [!] WARNING: Only {avail_mb} MB RAM available.")
            print(f"      FitGirl's decompressor needs ~3 GB free to avoid crashing.")
            print(f"      Close other applications (browser, Heroic, etc.) first.")
            print()

    if repack_size:
        try:
            free = shutil.disk_usage(existing_ancestor(install_base)).free
        except OSError:
            free = None
        if free is not None and free < repack_size * DISK_SPACE_WARN_MULTIPLIER:
            print(f"\n  [!] WARNING: Only {free / 1e9:.1f} GB free at {install_base}.")
            print(f"      This repack is {repack_size / 1e9:.1f} GB — installs often need "
                  f"as much again to extract, so this could run tight or fail partway through.")
            print()


def _choose_runner(args, game_dir: Path) -> Prefix:
    wine_prefix = game_dir / 'pfx'
    proton = find_proton()
    runner = select_runner(load_config().get('runner', 'auto'), proton)
    if runner == 'umu':
        label = f"umu-run + {proton.parent.name}"
    elif runner == 'proton':
        label = proton.parent.name
    else:
        label = "Wine (system)"

    base_env: dict[str, str] = {'WINEPREFIX': str(wine_prefix)}
    if runner in ('umu', 'proton'):
        base_env['STEAM_COMPAT_CLIENT_INSTALL_PATH'] = str(STEAM_ROOT)
        # umu derives its own compat-data path from WINEPREFIX; only the raw
        # `proton run` path needs STEAM_COMPAT_DATA_PATH set explicitly.
        if runner == 'proton':
            base_env['STEAM_COMPAT_DATA_PATH'] = str(game_dir)
    if args.debug:
        base_env['WINEDEBUG'] = 'warn,err,fixme'
        base_env['PROTON_LOG'] = '1'
        base_env['PROTON_LOG_DIR'] = str(LOG_DIR)
    else:
        # FitGirl installers spam Wine's default err+fixme channels, and we
        # capture that output — silencing it is a real speedup on a long install.
        base_env['WINEDEBUG'] = '-all'
    return Prefix(path=wine_prefix, runner=runner, proton=proton, label=label, env=base_env)


def _make_folder(job: 'S.Job') -> None:
    """The game's folder. Made only now, after every "Proceed?": aborting
    earlier leaves nothing behind. Proton/umu's file-lock code expects it to
    exist, and +C (no CoW/compression) only takes effect while it is empty."""
    if S.move_old_aside(job):
        log.print(f"           (saves are still in there; delete it once the reinstall works)")
    if job.game_dir.exists():
        # Over an installed game (an update, a resume): a snapshot first,
        # where the game has them, so "Roll back" can undo it.
        if registry_get(job.slug):
            auto_snapshot(job.slug, 'update', job.base)
    elif make_game_dir(job.game_dir):
        log.print(f"  Filesystem: a btrfs subvolume (snapshots can undo updates), "
                  f"CoW + compression off")
    else:
        log.print(f"  Filesystem: CoW + compression disabled for {job.game_dir}")


def _prepare_prefix(job: 'S.Job', pfx: Prefix) -> bool:
    """The prefix, made or (after asking) reused. Whether a game was there."""
    if not (pfx.path / 'drive_c').exists():
        init_prefix(job.game_dir, pfx.env, pfx.proton, pfx.runner, pfx.path)
        # A fresh prefix (new slug, or --force reinit) may be standing in for
        # one that was uninstalled earlier.
        _offer_save_import(job, pfx)
        return False
    log.print(f"  [!] '{job.slug}' already appears to be installed at {pfx.path}.")
    log.print(f"      Continuing reuses the existing prefix (e.g. to install an update")
    log.print(f"      or DLC repack on top). Pass --force for a fresh prefix instead.")
    if not job.args.yes and not S.said_yes("  Continue with the existing installation? [y/N] "):
        log.print("Aborted.")
        sys.exit(0)
    return True


def _offer_save_import(job: 'S.Job', pfx: Prefix) -> None:
    """The saves kept when this game was uninstalled, back into its prefix."""
    backup = latest_save_backup(job.slug)
    if not backup:
        return
    if job.args.import_save:
        do_restore = True
    elif job.args.yes:
        do_restore = False
        log.print(f"  Found a save backup from a previous install "
                  f"({backup.name}) — NOT importing it (pass --import-save "
                  f"to opt in).")
    else:
        do_restore = S.said_yes(f"  Found a save backup from a previous install "
                                f"({backup.name}). Import it into the new prefix? [y/N] ")
    if do_restore:
        from nexus import saves
        n, failed = (restore_manifest_saves(job.slug, saves.prefix_folders(pfx.path))
                     if is_manifest_backup(backup)
                     else restore_prefix_saves(job.slug, pfx.path)) or (0, [])
        if n:
            log.print(f"  Restored {n} save file(s) from {backup.name}.")
        if failed:
            log.print(f"  [!] {len(failed)} save file(s) from {backup.name} could "
                      f"not be restored, e.g. {failed[0]}")


def _run_setup_exe(job: 'S.Job', pfx: Prefix, setup_exe: Path, target: Path | None,
                   update: bool) -> int:
    """Run setup.exe, silently into `target` or with its window (None); its
    exit code. Bounded retry: a signal-killed attempt can retry in place; a
    normal exit (success or the installer's own nonzero code) does not."""
    setup_extra = inno_args(win_path(target, pfx.path)) if target else []
    # Silent installs also skip the VC++/DirectX redists and the installer's
    # music, and show no console window for its fake-site redirect script
    # (CONSOLE_HOST); every install keeps setup from opening FitGirl's site at
    # the end (browser_muted). The user's own WINEDLLOVERRIDES (from the
    # environment) is kept.
    skipped = setup_redists(setup_exe) if target else set()
    overrides = silent_setup_overrides(setup_exe, skipped) if target else None
    with browser_muted(pfx.path, pfx.env, pfx.runner, pfx.proton):
        for attempt in range(MAX_SETUP_RETRIES + 1):
            S.check_room(job)
            suffix = f" (attempt {attempt + 1}/{MAX_SETUP_RETRIES + 1})" if attempt else ""
            log.print(f"\n[3/4] Running {setup_exe.name} via {pfx.label}...{suffix}")
            if target:
                log.print(f"  Installing silently into {win_path(target, pfx.path)} — no setup "
                          f"window (--interactive shows it).")
                log.print("  Skipping its VC++/DirectX redists (Proton ships them) and its music:")
                log.print(f"    {', '.join(sorted(skipped))}\n")
            else:
                log.print("  The installer GUI will open. Follow the on-screen steps.")
                log.print("  You can install to any path — it stays inside this prefix.\n")

            job.report.stage('install', "Installing" if target else "Installing in the setup window")
            with job.report.measure(target, job.report.expected, update=update):
                rc = run_installer(setup_exe, setup_extra, prefix=pfx.path, env=pfx.env,
                                   runner=pfx.runner, proton=pfx.proton, overrides=overrides,
                                   name='setup.exe')

            if rc >= 0:
                S.say_setup_ended(rc)
                return rc

            if attempt == MAX_SETUP_RETRIES:
                log.print("\n  [!] Max retries reached — giving up on the installer step.")
                log.print(f"      Prefix retained at {pfx.path} for manual retry:")
                if pfx.runner == 'umu':
                    log.print(f"        WINEPREFIX=\"{pfx.path}\" GAMEID=umu-0 "
                              f"PROTONPATH=\"{pfx.proton.parent}\" umu-run \"{setup_exe}\"")
                else:
                    log.print(f"        WINEPREFIX=\"{pfx.path}\" wine \"{setup_exe}\"")
                sys.exit(1)

            if job.args.yes:
                log.print("  Retrying in the same prefix (--yes)...")
            elif S.ask("  Retry running the installer in the same prefix? "
                       "[Y/n] ") in (None, 'n', 'no'):
                log.print("Aborted.")
                sys.exit(1)


def _no_game(job: 'S.Job', pfx: Prefix, silent: bool) -> None:
    """No real game exe (Windows/Steam stubs are skipped) usually means the
    installer never actually ran: FitGirl's setup.exe often crashes on launch
    under a non-GE Proton. Say so and exit, and DON'T create phantom
    Steam/desktop entries for a game that isn't there."""
    log.print("\n  [!] NO GAME EXECUTABLE FOUND — the install did not complete.")
    build = pfx.proton.parent.name if pfx.proton else None
    if WINE_ABORTS:
        fn = re.search(r'unimplemented function (\S+?),', WINE_ABORTS[0])
        log.print(f"      Wine aborted before setup.exe could run: it called "
                  f"{fn.group(1) if fn else 'a function'},")
        log.print(f"      which {build or 'this Proton'} doesn't have. That means the "
                  f"Proton build is")
        log.print("      damaged (its Windows DLLs don't match its Linux side) — "
                  "not the repack.")
        why = damaged_protons().get(build or '')
        if why:
            log.print(f"      {build}: {why}.")
        tag = proton_repair_tag(build) if build else None
        log.print(f"      Fix: nexus-cli --proton-install {tag} --force, then retry."
                  if tag else "      Fix: reinstall that Proton build, then retry.")
        log.print(f"      Prefix kept for retry: {pfx.path}")
        log.print("\n  Skipping Steam/desktop/artwork (nothing to launch).")
        log.close()
        sys.exit(1)
    log.print("      The prefix contains only Windows/Steam stubs, so setup.exe")
    log.print("      likely crashed on launch (a quick exit + no extraction).")
    log.print("      FitGirl installers need a working x86-64 GE-Proton; the")
    log.print(f"      current runner is '{pfx.label}'.")
    log.print("      Fix: check the Proton build (nexus-cli --doctor), or install a")
    log.print(f"      GE-Proton release (--proton-install latest), then retry.")
    log.print(f"      Prefix kept for retry: {pfx.path}")
    if silent:
        log.print("      The silent installer may not suit this repack: try again with")
        log.print("      the setup window (--interactive).")
        emit_event('retry-interactive', {'slug': job.slug})
    log.print("\n  Skipping Steam/desktop/artwork (nothing to launch).")
    log.close()
    sys.exit(1)


def _install(args, install_base: Path, report: 'InstallReport') -> None:
    repack_dir = S.open_repack(args, report)
    _warn_bad_path(args, repack_dir)
    job = S.make_job(args, install_base, report, repack_dir)
    _warn_low_room(install_base, job.size)
    pfx = _choose_runner(args, job.game_dir)

    S.start_log(job)
    log.print(f"  Runner:      {pfx.label}")
    log.print(f"  Wine prefix: {pfx.path}")
    if args.force and job.game_dir.exists():
        log.print(f"  --force:     the existing install will be moved aside, not deleted")
    if log.log_path:
        log.print(f"  Log file:    {log.log_path}")
    if args.debug:
        log.print(f"  Debug:       ON (WINEDEBUG=warn,err,fixme  PROTON_LOG=1)")
    log.print(f"  Installer:   {'silent (no setup window)' if job.unattended else 'setup window'}")
    log.print()
    # Write system info to log before anything else
    log.system_info(repack_dir, pfx.path, pfx.label, pfx.env)
    if not args.yes:
        ans = S.ask("Proceed? [Y/n] ")
        if ans in (None, 'n', 'no'):
            log.print("\nAborted." if ans is None else "Aborted.")
            sys.exit(0)

    S.verify(job, '1/4')
    setup_exe = S.the_setup(job)

    log.print("\n[2/4] Setting up prefix...")
    report.stage('install', "Getting ready")
    _make_folder(job)
    S.mark_unfinished(job)
    update = _prepare_prefix(job, pfx)

    # Where a silent install goes: over the existing game when installing on
    # top (an update), else C:\\Games\\<slug>.
    target = None
    if job.unattended:
        target = (existing_install_root((registry_get(job.slug) or {}).get('exe'), pfx.path)
                  if update else None) or silent_target(pfx.path, job.slug)

    def find_game() -> list[tuple[int, Path]]:
        return (exe_candidates(target) if target else []) or \
            exe_candidates(pfx.path / 'drive_c')
    had_game = update and bool(find_game())
    rc = _run_setup_exe(job, pfx, setup_exe, target, update)

    # Deps: opt-in. Proton bundles the VC++ runtimes, d3dcompiler_47 and
    # DXVK, so the winetricks pass is dead weight (and harmful for dxvk) on
    # every modern build. --deps is the escape hatch for the rare game that
    # genuinely needs a verb.
    if args.deps and not args.no_deps:
        log.print(f"\n[4/4] Installing requested dependencies ({args.deps})...")
        install_deps(pfx.path, pfx.env, spec=args.deps, runner=pfx.runner, proton=pfx.proton)
    else:
        log.print("\n[4/4] Skipping winetricks deps — Proton ships the runtimes.")
        log.print("      Need one anyway?  --deps vcrun2019[,other_verb]")

    log.print("\nSearching for game executable...")
    report.stage('finish', "Looking for the game")
    cands = find_game()
    if not cands:
        _no_game(job, pfx, silent=bool(target))
    if had_game and rc != 0:
        refuse_failed_setup(job.slug, job.name, bool(target))
    game_exe = S.say_found(job, cands, pfx.path)

    report.stage('finish', "Adding it to your library")
    done = _finish_install(args, slug=job.slug, display_name=job.name, game_dir=job.game_dir,
                           wine_prefix=pfx.path, game_exe=game_exe, install_base=install_base,
                           runner=pfx.runner, proton=pfx.proton, repack=S.repack_facts(job))
    S.finish_repack(job, rc, done['config'], done['steam_pending'], "Trash")

    log.section("Done!")
    log.print(f"  Wine prefix:   {pfx.path}")
    log.print(f"  Launch script: {done['launch']}")
    if done['desktop_path']:
        log.print(f"  Desktop entry: {done['desktop_path']}")
    if done['steam_appid']:
        log.print(f"  Steam:         added to library (restart Steam to see it)")
    elif done['steam_pending']:
        log.print(f"  Steam:         waiting for Steam to close (nexus-cli --steam {job.slug})")
    if done['heroic_app_name']:
        log.print(f"  Heroic:        added as a sideloaded game (restart Heroic to see it)")
    if log.log_path:
        log.print(f"  Log file:      {log.log_path}")
    log.print(f"\n  To play:")
    log.print(f"    bash \"{done['launch']}\"")
    log.print()
    log.close()


def _finish_install(args, *, slug: str, display_name: str, game_dir: Path, wine_prefix: Path,
                    game_exe: Path, install_base: Path, runner: str, proton: Path | None,
                    repack: dict | None = None, extra: dict | None = None,
                    pin_proton: Path | None = None) -> dict:
    """The end of every install, once the game's files are in its prefix:
    launch.sh, artwork, Steam, the app menu, Heroic, then the registry entry.
    Shared by FitGirl installs (cmd_install) and any other game (cmd_import)."""
    # The Proton the game is *played* with (may differ from the installer's:
    # see resolve_game_proton). A reinstall keeps an existing launch profile.
    config = load_config()
    prev = registry_get(slug) or {}
    prof = prev.get('launch')
    base = None
    if getattr(args, 'use_base_profile', False) or getattr(args, 'use_protongen_default', False):
        # A new game follows the base launch profile (w-181), its Proton too;
        # an update keeps what it has (Steam's / Heroic's own options too).
        base = base_for_install(prev)
    if base:
        merged = merge_profile(base['profile'], {})
        pin = (prof or {}).get('proton') or (base['profile']['proton']
                                             if proton_by_name(base['profile']['proton']) else None)
        prof = {'proton': pin,
                'env': merged['env'], 'wrappers': merged['wrappers'], 'args': merged['args']}
        prev = {**prev, 'launch': prof}
        log.print(f"\nUsing your base launch profile: "
                  f"{format_launch_options(prof) or '(no options)'}")
    native = runner == 'native'          # a Linux build: no Proton, no prefix (w-209)
    from nexus.sources import needs_store_auth
    store_auth = needs_store_auth(extra)  # starts through nexus-cli --launch (w-232)
    play_proton = None if native else pin_proton or resolve_game_proton(prev, config) or proton
    umu_gameid = prev.get('umu_gameid')
    if runner == 'umu' and not umu_gameid:
        umu_gameid = resolve_umu_gameid(display_name)
        if umu_gameid:
            log.print(f"  umu-protonfixes id: {umu_gameid}")
    launch = write_launch_script(game_dir / 'launch.sh', None if native else game_dir,
                                 wine_prefix or game_dir, game_exe, slug, play_proton,
                                 display_name, runner=runner, launch=prof, gameid=umu_gameid,
                                 store=(extra or {}).get('store'))

    # 7. Integrations (Steam shortcut, desktop entry) — best-effort, never fatal
    artwork = None
    if not args.no_artwork:
        log.print("\nFetching artwork from SteamGridDB...")
        artwork = _best_effort("Artwork", fetch_artwork, display_name, slug, config)
        if artwork:
            log.print(f"  Got: {', '.join(sorted(k for k in artwork if not k.endswith('_url')))}")
        else:
            log.print("  No artwork (missing API key, no match, or offline) — skipping.")

    steam_appid_val = None
    steam_pending = False
    if not args.no_steam and config.get('steam', True) and args.defer_steam \
            and steam_is_running():
        # Steam would overwrite the shortcut on exit; the GUI adds it with
        # `--steam <slug>` once Steam is closed, instead of the whole install
        # waiting for that.
        steam_pending = True
        log.print("\nSteam is running — the Steam shortcut is added once Steam is closed.")
    elif not args.no_steam and config.get('steam', True):
        steam_appid_val = _best_effort(
            "The Steam shortcut", add_steam_shortcut_native,
            display_name, slug, game_exe, game_dir, play_proton, artwork,
            launch_options=format_launch_options(prof) if profile_owns_options(prof) else None,
            native=native, store_auth=store_auth)

    desktop_path = None
    if not args.no_desktop and config.get('desktop', True):
        desktop_path = _best_effort("The app-menu entry", write_desktop_entry,
                                    display_name, slug, launch, artwork, store_auth=store_auth)

    heroic_app_name = None
    if not args.no_heroic and config.get('heroic', True) and not native and not store_auth:
        heroic_app_name = _best_effort(
            "The Heroic entry", add_heroic_entry,
            display_name, slug, game_exe, wine_prefix, play_proton, artwork,
            force_proton=_proton_is_explicit(prev, config),
            launch=prof if profile_owns_options(prof) else None)

    register_game(
        slug=slug, display_name=display_name, exe=game_exe,
        compatdata=None if native else game_dir,
        wine_prefix=wine_prefix, launcher=launch, source='install',
        install_base=install_base, steam_appid=steam_appid_val or prev.get('steam_appid'),
        has_desktop=bool(desktop_path), artwork_dir=ARTWORK_DIR / slug,
        heroic_app_name=heroic_app_name,
        proton=play_proton.parent.name if play_proton else None,
        umu_gameid=umu_gameid, repack=repack, extra=extra)
    clear_incomplete_marker(game_dir)
    if base:
        update_registry_entry(slug, launch=_stamp(prof, FOLLOW_SOURCE),
                              launch_base={'follow': True, 'rev': base['rev'],
                                           'sh_rev': base['rev']})
    return {'config': config, 'launch': launch, 'desktop_path': desktop_path,
            'steam_appid': steam_appid_val, 'steam_pending': steam_pending,
            'heroic_app_name': heroic_app_name}


# Siblings, imported last: they import this module too, and every use
# below is inside a function, so the cycle resolves at call time.
from . import installsteps as S  # noqa: E402
from .apply import _proton_is_explicit, _stamp, profile_owns_options  # noqa: E402
from .config import load_config  # noqa: E402
from .desktop import write_desktop_entry  # noqa: E402
from .heroic import add_heroic_entry  # noqa: E402
from .launchbase import base_for_install, FOLLOW_SOURCE  # noqa: E402
from .launchprofile import format_launch_options, merge_profile  # noqa: E402
from .registry import register_game, registry_get, update_registry_entry  # noqa: E402
from .repack import (clear_incomplete_marker, DISK_SPACE_WARN_MULTIPLIER, exe_candidates,
    existing_install_root, inno_args, InstallReport, MAX_SETUP_RETRIES, refuse_failed_setup,
    read_meminfo, setup_redists, silent_setup_overrides, silent_target)  # noqa: E402
from .runner import (browser_muted, damaged_protons, find_proton, init_prefix,
    install_deps, proton_by_name, proton_repair_tag, resolve_game_proton, resolve_umu_gameid,
    run_installer, select_runner, write_launch_script)  # noqa: E402
from .sgdb import fetch_artwork  # noqa: E402
from .snapshots import auto_snapshot, make_game_dir  # noqa: E402
from .steam import add_steam_shortcut_native, steam_is_running  # noqa: E402
from .savedata import (is_manifest_backup, latest_save_backup, restore_manifest_saves,  # noqa: E402
                       restore_prefix_saves)
