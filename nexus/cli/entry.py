"""nexus-cli's entry point: the options (build_parser), the command table
(COMMANDS) and main()."""

import argparse
import json
import re
import signal
import sys
import time
from pathlib import Path

from nexus import features, paths as NX, platform

from .common import (_handle_sigterm, emit_event, INSTALL_BASE, Logger, require_slug,
    use_logger, watch_gui_cancel)


def main() -> None:
    """The CLI, with a last line of defence: an unexpected exception still
    ends with one readable line on stderr and, for --json, a JSON error on
    stdout (the GUI parses stdout — a bare traceback there reads as "bad
    JSON")."""
    try:
        _main()
    except (SystemExit, KeyboardInterrupt):
        raise
    except Exception as e:                 # noqa: BLE001 — reported, then exit 1
        _keep_crash(e)
        import traceback
        traceback.print_exc(file=sys.stderr)
        msg = f"{type(e).__name__}: {e}"
        if '--json' in sys.argv[1:]:
            print(json.dumps({'error': {'kind': 'internal', 'message': msg}}))
        print(f"nexus-cli: internal error — {msg}", file=sys.stderr)
        sys.exit(1)


def _keep_crash(e: Exception) -> None:
    """A crash file for --report-collect: the option names given, never
    their values. Can't raise."""
    try:
        from nexus.report import crash
        known = set(build_parser()._option_string_actions)
        flags = [a.split('=', 1)[0] for a in sys.argv[1:] if a.split('=', 1)[0] in known]
        crash.record('cli-internal', e, flags=flags)
    except Exception:                      # noqa: BLE001 — the error itself matters more
        pass


# Options whose value (or first value) names a managed game by slug. They
# become paths (install dir, artwork, saves), so they are checked up front:
# `--uninstall ..` must not reach the folder above the install base.
_SLUG_OPTS = {
    'uninstall': '--uninstall', 'discard_incomplete': '--discard-incomplete',
    'restore_saves': '--restore-saves', 'backup_saves': '--backup-saves',
    'save_backups': '--save-backups',
    'check_integrity': '--check-integrity',
    'launch': '--launch', 'stop': '--stop', 'steam': '--steam', 'remove_steam': '--remove-steam',
    'heroic': '--heroic', 'remove_heroic': '--remove-heroic',
    'refetch_art': '--refetch-art', 'repair_launchers': '--repair-launchers',
    'show_launch': '--show-launch', 'set_launch': '--set-launch', 'keep_try': '--keep-try',
    'set_proton': '--proton', 'from_protongen': '--from-protongen',
    'protongen_default': '--protongen-default', 'apply_launch': '--apply-launch',
    'follow_base': '--follow-base', 'reset_to_base': '--reset-to-base',
    'set_exe': '--set-exe', 'rename': '--rename', 'prefix_tool': '--prefix-tool',
    'track_session': '--track-session', 'apply_recipe': '--apply-recipe',
    'explain_log': '--explain-log', 'move': '--move', 'snapshots': '--snapshots',
    'snapshot': '--snapshot', 'rollback': '--rollback', 'delete_snapshot': '--delete-snapshot',
    'snapshots_enable': '--snapshots-enable', 'report_game': '--game',
}


_SLUG_OPTS_ALL = {'protongen_default', 'apply_launch'}   # also take 'all'


def _check_slug_args(args) -> None:
    for dest, flag in _SLUG_OPTS.items():
        v = getattr(args, dest, None)
        if isinstance(v, (list, tuple)):
            v = v[0] if v else None
        if not v or (v == 'all' and dest in _SLUG_OPTS_ALL):
            continue
        require_slug(v, flag)


def build_parser() -> argparse.ArgumentParser:
    """Every nexus-cli option (the GUI drives the same flags)."""
    parser = argparse.ArgumentParser(
        prog='nexus-cli',
        description='Nexus backend: install FitGirl repacks, manage Steam/Heroic entries, Proton builds and cleanup.',
    )
    parser.add_argument('repack_dir', nargs='?', default='.',
                        help='Path to the FitGirl repack folder (default: current dir)')
    parser.add_argument('--name', help='Override auto-detected game name')
    parser.add_argument('--verify', action='store_true',
                        help='Verify MD5 checksums before installing (slow for large files)')
    parser.add_argument('--no-deps', action='store_true',
                        help='Force-skip winetricks deps even if --deps was given '
                             '(deps are already off by default)')
    parser.add_argument('--force', action='store_true',
                        help='Start from a fresh prefix: an existing install of this game is '
                             'moved aside to <slug>.old-<time> (not deleted)')
    parser.add_argument('--install-dir', default=None,
                        help='Base install directory. Overrides config [install] base; '
                             f'default {INSTALL_BASE}')
    parser.add_argument('--log', action='store_true',
                        help='Save full log to ~/.local/share/nexus/logs/<game>-<time>.log')
    parser.add_argument('--debug', action='store_true',
                        help='Enable verbose Wine/Proton debug output (implies --log)')
    parser.add_argument('--skip-mem-check', action='store_true',
                        help='Bypass the pre-install memory hard-stop (use if you know '
                             'your system can handle it; not recommended)')
    parser.add_argument('--skip-disk-check', action='store_true',
                        help='Bypass the pre-install disk-space hard-stop (use if you '
                             'know your system can handle it; not recommended)')
    parser.add_argument('--no-steam', action='store_true',
                        help='Do not add the installed game to Steam')
    parser.add_argument('--no-desktop', action='store_true',
                        help='Do not create a desktop-menu launcher entry')
    parser.add_argument('--no-heroic', action='store_true',
                        help='Do not add the installed game to Heroic (sideloaded)')
    parser.add_argument('--no-artwork', action='store_true',
                        help='Do not fetch cover/hero/logo/icon art from SteamGridDB')
    parser.add_argument('--deps', metavar='SPEC',
                        help="Install winetricks verbs into the prefix: 'all' or a "
                             "comma list (e.g. vcrun2019,d3dcompiler_47). Off by "
                             "default — Proton already ships the usual runtimes")
    parser.add_argument('-y', '--yes', action='store_true',
                        help='Auto-confirm proceed/continue prompts (non-interactive)')
    parser.add_argument('--list', action='store_true',
                        help='List managed games (with Steam/desktop status) and exit')
    parser.add_argument('--json', action='store_true',
                        help='With --list or --scan, emit machine-readable JSON; with '
                             '--launch, one JSON result (with --wait: exit code, duration, '
                             'log) on stdout')
    parser.add_argument('--sizes', action='store_true',
                        help='With --list, (re)compute and cache each managed game\'s '
                             'on-disk size (stats only, but slow for a large library)')
    parser.add_argument('--uninstall', metavar='SLUG',
                        help='Remove a game (prefix + Steam shortcut + desktop entry) and exit')
    parser.add_argument('--make-room', nargs='+', metavar='PATH=BYTES', dest='make_room',
                        help='Which games to uninstall so BYTES more fit on the drive of each '
                             'PATH: least recently played first, only games whose saves '
                             'were found (or never played); --json for the app')
    parser.add_argument('--keep', metavar='SLUG,...',
                        help='With --make-room, games that must stay (running or busy)')
    parser.add_argument('--save-backup', action='store_true', dest='save_backup',
                        help='With --uninstall, back up detected save-game files before '
                             'removing the prefix (default: off — asks interactively unless '
                             '--yes is also given, in which case saves are NOT backed up)')
    parser.add_argument('--remove-snapshots', action='store_true', dest='remove_snapshots',
                        help="With --uninstall, also delete the game's btrfs snapshots "
                             '(they hold copies of its saves; default: kept, asks '
                             'interactively unless --yes is also given)')
    parser.add_argument('--import-save', action='store_true', dest='import_save',
                        help='On install, restore a previous save backup if one exists: into '
                             'the fresh Wine prefix, or on Windows back to the '
                             "game's save folders through the Ludusavi manifest "
                             '(default: off — asks interactively unless --yes '
                             'is also given, in which case no backup is imported)')
    parser.add_argument('--use-base-profile', action='store_true', dest='use_base_profile',
                        help="On install, have the game follow your base launch profile "
                             "(launch options + Proton) unless it already has options of "
                             "its own")
    parser.add_argument('--use-protongen-default', action='store_true',
                        dest='use_protongen_default',
                        help="Internal (used by the app): the old name of --use-base-profile")
    parser.add_argument('--interactive', action='store_true',
                        help="Show FitGirl's setup window and click through it yourself "
                             "(default: install silently into the prefix's C:\\Games\\<slug>; "
                             "config [install] unattended = false makes this the default)")
    parser.add_argument('--unpack', choices=('run', 'extract'), default=None,
                        help="With --import of a GOG installer: unpack it with innoextract "
                             "(extract) or run it (run). Default: config [install] unpack")
    parser.add_argument('--unattended', action='store_true',
                        help='Install silently even if config [install] unattended = false')
    parser.add_argument('--from-torrent', metavar='HASH', dest='from_torrent',
                        help=argparse.SUPPRESS)       # the download this install is from
    parser.add_argument('--defer-steam', action='store_true', dest='defer_steam',
                        help="If Steam is running when the install finishes, don't wait for "
                             "it: the installed event says steam_pending, and the shortcut "
                             "waits for a later `--steam <slug>` (the GUI does this once Steam is closed)")
    parser.add_argument('--trash-repack', action='store_true', dest='trash_repack',
                        help='After a successful install, move the repack folder to the '
                             'Trash (config [install] trash_repack = true does it always)')
    parser.add_argument('--trash-repack-dir', metavar='PATH', dest='trash_repack_dir',
                        help='Move a repack folder (one with a setup.exe) to the Trash and exit')
    parser.add_argument('--discard-incomplete', metavar='SLUG', dest='discard_incomplete',
                        help='Move an unfinished install (cancelled or failed, not in the '
                             'library) to the Trash and exit')
    parser.add_argument('--achievements', metavar='GAME',
                        help="A Steam game's achievements (appid or steam-<appid>), or "
                             "'recent' for the newest unlocks across games, or 'rarest' "
                             "for your rarest unlocks (Steam's public global percentages, "
                             "cached); from Steam's local cache, read-only (use --json)")
    parser.add_argument('--restore-saves', metavar='SLUG', dest='restore_saves',
                        help="Re-copy a managed game's most recent save backup (or the "
                             "one --from names) into its current prefix and exit")
    parser.add_argument('--from', metavar='NAME', dest='from_backup',
                        help='With --restore-saves: the save backup to put back, as '
                             '--save-backups names it')
    parser.add_argument('--save-backups', metavar='SLUG', dest='save_backups',
                        help="List a game's save backups, newest first (--json), and exit")
    parser.add_argument('--backup-saves', metavar='SLUG', dest='backup_saves',
                        help="Copy a managed game's save files into a new save backup "
                             "now (what --restore-saves puts back) and exit")
    parser.add_argument('--auto', action='store_true', dest='auto_backup',
                        help="With --backup-saves: the backup after a play session (the "
                             "launch tracker runs it): only when the saves changed and "
                             "[saves] auto_backup is on; keeps the newest few automatic ones")
    parser.add_argument('--check-integrity', metavar='SLUG', dest='check_integrity',
                        help="Hash a managed game's installed files against a saved "
                             "baseline (creating one on first run) to catch corruption, "
                             "then exit")
    parser.add_argument('--rebaseline', action='store_true',
                        help='With --check-integrity, accept the current files as the '
                             'new baseline instead of comparing against the old one')
    parser.add_argument('--clean-orphan-compatdata', metavar='APPID', dest='clean_orphan',
                        help="Move a stray compatdata prefix (see --doctor) out of "
                             "Steam's way and exit. Never deletes it outright.")
    parser.add_argument('--add-steam', metavar='PATH', dest='add_steam',
                        help='Add an already-installed game (folder or .exe) to Steam '
                             '+ desktop menu and exit (use --name to set its title)')
    parser.add_argument('--launch', metavar='SLUG',
                        help='Launch a managed game by slug and exit')
    parser.add_argument('--try-proton', metavar='BUILD', dest='try_proton',
                        help='With --launch: this one run with another installed Proton '
                             '(umu launchers; nothing is saved)')
    parser.add_argument('--try-env', metavar='KEY=VALUE', dest='try_env', action='append',
                        default=[],
                        help='With --launch: set an environment variable for this one run, '
                             'over the launch profile (repeatable; nothing is saved)')
    parser.add_argument('--try-unset', metavar='KEY', dest='try_unset', action='append',
                        default=[],
                        help="With --launch: leave one of the launch profile's environment "
                             'variables, or a wrapper program by name (e.g. mangohud), out of '
                             'this one run (repeatable)')
    parser.add_argument('--try-wrapper', metavar='PROGRAM', dest='try_wrapper',
                        action='append', default=[],
                        help='With --launch: run this one run inside a wrapper program, '
                             'one shell-quoted program per flag, e.g. "gamemoderun" or '
                             '"gamescope -W 1920 -H 1080"; replaces a profile wrapper of '
                             'the same program (repeatable)')
    parser.add_argument('--try-place', metavar='NAME=WHERE', dest='try_place',
                        action='append', default=[],
                        help="With --try-wrapper: where that program goes among the profile's "
                             "wrappers: first (outermost), last (innermost) or after:NAME; "
                             "without it a new wrapper takes Nexus's order (repeatable)")
    parser.add_argument('--pause', metavar='SLUG',
                        help='Freeze a running repack (SIGSTOP everything in its prefix)')
    parser.add_argument('--resume', metavar='SLUG', help='Thaw a paused repack')
    parser.add_argument('--pause-toggle', nargs='?', const='', metavar='SLUG',
                        dest='pause_toggle',
                        help='Pause or resume (no slug: the one repack running) — '
                             'handy as a compositor key binding')
    parser.add_argument('--stop', metavar='SLUG',
                        help='Quit a running game (repack, Steam or Heroic): ask it to '
                             'close, end it after 10 s')
    parser.add_argument('--benchmark', metavar='SLUG',
                        help='Launch a repack with MangoHud frame-time logging')
    parser.add_argument('--bench-seconds', type=int, default=60, dest='bench_seconds',
                        help='With --benchmark: how long to log (default 60)')
    parser.add_argument('--bench-delay', type=int, default=30, dest='bench_delay',
                        help='With --benchmark: seconds after launch before logging '
                             '(default 30; Shift+F2 starts it by hand)')
    parser.add_argument('--bench-results', metavar='SLUG', dest='bench_results',
                        help="A repack's benchmark runs (avg / 1%% / 0.1%% low fps)")
    parser.add_argument('--launch-via', nargs=2, metavar=('SLUG', 'steam|nexus'),
                        dest='launch_via',
                        help='Play a repack through its Steam shortcut (Steam Input, overlay, '
                             'recording) or straight from Nexus (the default)')
    parser.add_argument('--from-steam', action='store_true', dest='from_steam',
                        help=argparse.SUPPRESS)       # w-232: a Steam shortcut's --launch
    parser.add_argument('--wait', action='store_true',
                        help='With --launch: stay until the game exits (for Sunshine)')
    parser.add_argument('--sunshine', metavar='GAME',
                        help='Add or update a game in Sunshine (slug, steam-<appid> or Heroic slug)')
    parser.add_argument('--remove-sunshine', metavar='GAME', dest='remove_sunshine',
                        help="Remove a game's Sunshine entry")
    parser.add_argument('--steam', metavar='SLUG', dest='steam',
                        help='Add a Steam shortcut for a managed game (by slug) and exit')
    parser.add_argument('--remove-steam', metavar='SLUG', dest='remove_steam',
                        help='Remove just the Steam shortcut for a game and exit')
    parser.add_argument('--heroic', metavar='SLUG', dest='heroic',
                        help='Add a managed game (by slug) to Heroic as a sideloaded app and exit')
    parser.add_argument('--remove-heroic', metavar='SLUG', dest='remove_heroic',
                        help='Remove just the Heroic sideload entry for a game and exit')
    parser.add_argument('--art-variants', metavar='GAME', dest='art_variants',
                        help='Internal (used by the app): SteamGridDB images to choose from for a game (any source); '
                             'use with --kind and --page')
    parser.add_argument('--kind', choices=sorted(SGDB_KINDS), default='cover',
                        help='Art kind for --art-variants / --set-art')
    parser.add_argument('--page', type=int, default=0, help='Internal (used by the app): result page for --art-variants')
    parser.add_argument('--set-art', metavar='GAME', dest='set_art',
                        help='Use a SteamGridDB image (--url) for a game, or --reset it')
    parser.add_argument('--url', help='Image URL for --set-art (SteamGridDB only)')
    parser.add_argument('--reset', action='store_true', help='With --set-art or --set-sgdb: back to the default')
    parser.add_argument('--sgdb-search', metavar='NAME', dest='sgdb_search',
                        help='Search SteamGridDB games by name (to pick the right match)')
    parser.add_argument('--folder-cover', metavar='NAME', dest='folder_cover',
                        help="Internal (the Install page): a cover image URL for a folder's "
                             "name from SteamGridDB (needs the key; sends the name there)")
    parser.add_argument('--set-sgdb', metavar='GAME', dest='set_sgdb',
                        help='Pin the SteamGridDB game (--id, --sgdb-name) a game fetches art '
                             'from, or --reset to automatic matching')
    parser.add_argument('--id', type=int, dest='sgdb_gid', help='SteamGridDB game id for --set-sgdb')
    parser.add_argument('--sgdb-name', dest='sgdb_name', help='Its name, for display (--set-sgdb)')
    parser.add_argument('--fill-art', action='store_true', dest='fill_art',
                        help='Fetch missing hero/logo/banner art from SteamGridDB for every game')
    parser.add_argument('--if-stale', action='store_true', dest='if_stale',
                        help='Internal (used by the app): with --fill-art, only if it has not run in the last day')
    parser.add_argument('--refetch-art', metavar='SLUG', dest='refetch_art',
                        help='Re-download SteamGridDB artwork for a game and exit')
    parser.add_argument('--reindex', action='store_true',
                        help='Backfill the game registry from a filesystem scan and exit')
    parser.add_argument('--scan', action='store_true',
                        help='Look for extracted repack folders (default: ~/Downloads) '
                             'and suggest them for install, then exit')
    parser.add_argument('--scan-dir', metavar='DIR', dest='scan_dir',
                        help='Folder to search with --scan. Overrides config '
                             '[install] scan_dir; default ~/Downloads')
    parser.add_argument('--detect', metavar='PATH',
                        help="Internal (used by the app): print a repack folder's detected name/slug "
                             "and whether it's already installed, as JSON, then exit")
    parser.add_argument('--steam-account', metavar='ACCOUNT', dest='steam_account',
                        help='Steam account to add shortcuts to (accountid, steamid64, login '
                             'name or persona name). Overrides config [integrations] '
                             'steam_account; see --list-steam-accounts')
    parser.add_argument('--list-steam-accounts', action='store_true',
                        dest='list_steam_accounts',
                        help='List the Steam accounts on this machine, show which one '
                             'shortcuts would go to, and exit')
    parser.add_argument('--doctor', action='store_true',
                        help='Check that wine/umu/proton/steam/deps are all present and exit')
    parser.add_argument('--setup-facts', action='store_true', dest='setup_facts',
                        help='Print what first-run Setup shows (drives and free space, the '
                             'torrent client and its folder, what blocks an install) and exit; '
                             'read-only, creates no folder. Use with --json')
    parser.add_argument('--prune', action='store_true',
                        help='List games deleted outside Nexus; with --yes, drop their '
                             'registry, Steam, Heroic and app-menu entries')
    parser.add_argument('--repair-launchers', metavar='SLUG', nargs='?', const='',
                        dest='repair_launchers',
                        help='Regenerate launch.sh for all managed games (or one SLUG) with '
                             'the current runner/template, then exit')
    g = parser.add_argument_group('per-game settings (launch profile)')
    g.add_argument('--show-launch', metavar='SLUG', dest='show_launch',
                   help="Show a game's Proton, launch options and protongen status "
                        "(add --json for machine-readable output)")
    g.add_argument('--set-launch', nargs=2, metavar=('SLUG', 'OPTIONS'), dest='set_launch',
                   help='Set launch options for a game and apply them to launch.sh, Steam '
                        'and Heroic. OPTIONS is a Steam launch-options string '
                        '(e.g. "PROTON_ENABLE_WAYLAND=1 mangohud %%command%%"), a umu '
                        'command line, or a protongen preset code (protongen:v1:...). '
                        'An empty string clears them.')
    g.add_argument('--keep-try', metavar='SLUG', dest='keep_try',
                   help='Keep one-run changes for good: merge the --try-env, --try-unset, '
                        '--try-wrapper and --try-place given with it into the game\'s '
                        'launch profile '
                        'exactly as a --launch try run does, save it and apply it to '
                        'launch.sh, Steam and Heroic (protongen\'s Keep)')
    g.add_argument('--proton', nargs=2, metavar=('SLUG', 'BUILD'), dest='set_proton',
                   help="Play a game with a specific installed Proton build ('default' to "
                        "unpin), applied to launch.sh, Steam and Heroic")
    g.add_argument('--from-protongen', metavar='SLUG', dest='from_protongen',
                   help="Import protongen's saved tuning for a game (read-only from "
                        "~/.config/protongen/state.toml) and apply it everywhere")
    g.add_argument('--protongen-default', metavar='SLUG', dest='protongen_default',
                   help="Internal (used by the app): the old name of --follow-base SLUG on "
                        "starting from the base ('all': --apply-base-all)")
    g.add_argument('--base-profile', action='store_true', dest='base_profile',
                   help="Show your base launch profile, which games follow it and which have "
                        "changes of their own (--json for the app). The first use imports "
                        "protongen's default profile once")
    g.add_argument('--set-base', metavar='OPTIONS', dest='set_base',
                   help="Set the base launch profile from a launch line (like --set-launch); "
                        "every game following it gets it at its next launch")
    g.add_argument('--base-perf', nargs='+', metavar='KEY=VALUE', dest='base_perf',
                   help="Performance switches on the base profile (the keys --perf takes, "
                        "but lsfg); 'show' alone prints them")
    g.add_argument('--base-edit', action='store_true', dest='base_edit',
                   help="Merge the --try-env, --try-unset, --try-wrapper and --try-place "
                        "given with it into the base profile for good")
    g.add_argument('--base-new-games', metavar='on|off', dest='base_new_games',
                   help="Whether new installs follow the base profile (default on)")
    g.add_argument('--base-seen', action='store_true', dest='base_seen',
                   help="Internal (used by the app): the one-time note about the base "
                        "imported from protongen was read")
    g.add_argument('--follow-base', nargs=2, metavar=('SLUG', 'on|off'), dest='follow_base',
                   help="Make a game follow the base profile (its own options stay as its "
                        "changes) or stop (it keeps its options), then apply it everywhere")
    g.add_argument('--reset-to-base', nargs='+', metavar=('SLUG', 'KEY'), dest='reset_to_base',
                   help="Drop a game's changes over the base profile: all of them, or the "
                        "variables / wrapper programs / args named; then apply it everywhere")
    g.add_argument('--apply-base-all', action='store_true', dest='apply_base_all',
                   help="Every game without options of its own follows the base profile; "
                        "then rewrite launch.sh, Steam and Heroic of every following game "
                        "(close Steam first)")
    g.add_argument('--this-pc', action='store_true', dest='this_pc',
                   help="What Nexus found about this PC for launch settings: GPU and its "
                        "generation, ray tracing, HDR display, Wayland, ntsync, the launch "
                        "tools installed (--json for the app)")
    g.add_argument('--this-pc-set', nargs='+', metavar='KEY=on|off|auto', dest='this_pc_set',
                   help="Correct what was found about this PC, e.g. hdr=on (an HDR display "
                        "Nexus can't detect) or gpu_gen=rdna4; auto goes back to detection")
    g.add_argument('--apply-launch', metavar='SLUG', dest='apply_launch',
                   help="Re-apply a game's settings to launch.sh, its desktop entry, and "
                        "its Steam shortcut / Heroic entry if it has them ('all' for "
                        "every game)")
    g.add_argument('--set-exe', nargs=2, metavar=('SLUG', 'EXE'), dest='set_exe',
                   help='Point a game at a different .exe (when auto-detection picked the '
                        'wrong one) and re-apply')
    g.add_argument('--rename', nargs=2, metavar=('SLUG', 'NAME'), dest='rename',
                   help="Change a game's display name everywhere (slug stays the same)")
    g.add_argument('--list-protons', action='store_true', dest='list_protons',
                   help='List installed Proton builds (with --json for the GUI)')
    g.add_argument('--prefix-tool', nargs=2, metavar=('SLUG', 'TOOL'), dest='prefix_tool',
                   help="Run a tool in a game's prefix: winecfg, regedit, winetricks, or "
                        "kill (stop everything running in it)")
    g.add_argument('--steam-base', nargs=2, metavar=('APPIDS', 'on|off'), dest='steam_base',
                   help="Internal (used by the app): make Steam games follow the base profile "
                        "through a hook before %%command%% in their Steam launch options, or "
                        "stop ('all off' removes every hook). APPIDS: an appid or a comma "
                        "list. Waits for Steam to close; --force skips the safety checks")
    g.add_argument('--steam-base-status', nargs='?', const='', metavar='APPID',
                   dest='steam_base_status',
                   help="Internal (used by the app): which Steam games follow the base "
                        "profile, or one game's state and effective launch line (--json)")
    g.add_argument('--steam-base-flush', action='store_true', dest='steam_base_flush',
                   help="Internal (used by the app): write Steam launch option changes that "
                        "waited for Steam to close, and put the hook back if it is missing")
    parser.add_argument('--track-session', nargs=2, metavar=('SLUG', 'LAUNCHER'),
                        dest='track_session', help=argparse.SUPPRESS)
    parser.add_argument('--send-store-playtime', action='store_true', dest='send_store_playtime',
                        help="Internal: send queued play time to Epic and GOG (the launch "
                             "tracker starts it after a session; [epic]/[gog] send_playtime)")
    parser.add_argument('--orphans', action='store_true',
                        help='List stray Steam compatdata prefixes (with --json for the GUI)')
    gm = parser.add_argument_group('moving, adding and snapshots')
    gm.add_argument('--move', nargs=2, metavar=('SLUG', 'DIR'),
                    help="Move an installed game to another folder or drive (DIR is the new "
                         "base: the game goes to DIR/SLUG); the old copy is kept as .old-*")
    gm.add_argument('--move-targets', action='store_true', dest='move_targets',
                    help='Internal (used by the app): folders a game can be moved to, with free space (--json)')
    gm.add_argument('--import', metavar='PATH', dest='import_path',
                    help='Add any Windows game: an offline installer (.exe/.msi; Inno Setup '
                         'ones run silently) or a folder holding the game (--name sets the title)')
    gm.add_argument('--add-exe', metavar='EXE', dest='add_exe',
                    help="Add a game that's already installed (e.g. by a launcher Nexus "
                         "doesn't support) by its .exe, where it is; --name sets the title")
    gm.add_argument('--in-prefix', action='store_true', dest='in_prefix',
                    help="With --add-exe on Linux: run it in the Wine prefix it's in "
                         "instead of a new one")
    gm.add_argument('--snapshots', metavar='SLUG',
                    help="A game's btrfs snapshots (--json)")
    gm.add_argument('--snapshot', metavar='SLUG', help='Snapshot a game now')
    gm.add_argument('--rollback', nargs=2, metavar=('SLUG', 'SNAPSHOT'),
                    help='Put a game back the way it was in a snapshot')
    gm.add_argument('--delete-snapshot', nargs=2, metavar=('SLUG', 'SNAPSHOT'),
                    dest='delete_snapshot', help='Delete one snapshot')
    gm.add_argument('--snapshots-enable', metavar='SLUG', dest='snapshots_enable',
                    help='Make an older game snapshot-ready (a reflink copy into its own '
                         'btrfs subvolume: instant, no extra space)')
    gb = parser.add_argument_group('settings backup')
    gb.add_argument('--export-settings', metavar='FILE', dest='export_settings',
                    help='Save your Nexus settings, library choices, game list, play history '
                         'and art picks to one file (not saves, not secrets unless --with-secrets)')
    gb.add_argument('--with-art', action='store_true', dest='with_art',
                    help='With --export-settings: the picked artwork images too')
    gb.add_argument('--with-secrets', action='store_true', dest='with_secrets',
                    help='With --export-settings: keep API keys, tokens and passwords in it')
    gb.add_argument('--import-settings', metavar='FILE', dest='import_settings',
                    help='Bring settings saved with --export-settings to this machine '
                         '(--dry-run shows what would change)')
    g2 = parser.add_argument_group('library')
    g2.add_argument('--library', action='store_true',
                    help='List every game: Nexus installs, Steam and Heroic store games '
                         '(with --json for the GUI)')
    g2.add_argument('--owned', action='store_true',
                    help='With --library: also games you own but have not installed '
                         '(Steam via Game-db, Epic/GOG via Heroic)')
    g2.add_argument('--every-copy', action='store_true', dest='every_copy',
                    help=argparse.SUPPRESS)          # the window: its own duplicate setting
    g2.add_argument('--running', action='store_true',
                    help='Internal (used by the app): which library games are running right now')
    g2.add_argument('--open-url', metavar='URL', dest='open_url',
                    help='Internal (used by the app): launch/open a steam:// or heroic:// URL (e.g. steam://rungameid/APPID)')
    g2.add_argument('--update-fetch', action='store_true', dest='update_fetch',
                    help="Internal (used by the app): download the newer Nexus installer and "
                         "check it against the release's SHA256SUMS (Windows and AppImage: Update)")
    g2.add_argument('--update-prepare', action='store_true', dest='update_prepare',
                    help="Internal (used by the app): fetch the newer release into this git "
                         "clone and check it can run here; changes nothing (Linux: Update)")
    g2.add_argument('--update-apply', metavar='SHA', dest='update_apply',
                    help="Internal (used by the app): once the window has closed, switch this "
                         "git clone to SHA and start Nexus again; goes back if it won't start")
    g3 = parser.add_argument_group('cleanup')
    g3.add_argument('--cleanup-scan', action='store_true', dest='cleanup_scan',
                    help='List what can be cleaned up (stray prefixes, caches, old logs, '
                         'installed repacks, ...) — add --json for the GUI')
    g3.add_argument('--cleanup', nargs='+', metavar='ID',
                    help='Clean up the given candidate ids (from --cleanup-scan): moved to '
                         'the Trash, or quarantined for stray prefixes')
    g3.add_argument('--forever', action='store_true',
                    help='With --cleanup, delete permanently instead of using the Trash')
    g3.add_argument('--quarantine-restore', metavar='NAME', dest='quarantine_restore',
                    help='Put a quarantined prefix back where it came from')
    g4 = parser.add_argument_group('Proton builds')
    g4.add_argument('--protons', action='store_true',
                    help='Installed Proton builds, who uses each, and available updates')
    g4.add_argument('--proton-releases', action='store_true', dest='proton_releases',
                    help='List recent GE-Proton releases')
    g4.add_argument('--refresh', action='store_true',
                    help='Bypass the cache for --protons, --proton-releases, --news, '
                         '--protondb, --friends and the Game-db flags')
    g4.add_argument('--proton-install', metavar='TAG', dest='proton_install',
                    help="Download, verify and install a GE-Proton release ('latest' or a tag)")
    g4.add_argument('--proton-remove', metavar='NAME', dest='proton_remove',
                    help='Move a user-installed Proton build to the Trash (refuses if in use)')
    g4.add_argument('--proton-migrate', nargs=2, metavar=('OLD', 'NEW'), dest='proton_migrate',
                    help='Point every Nexus, Steam and Heroic game using OLD at NEW')
    g5 = parser.add_argument_group('tips and protongen')
    g5.add_argument('--protondb', nargs='+', metavar='APPID',
                    help='ProtonDB tiers for Steam appids (cached a day)')
    g5.add_argument('--game-tips', metavar='GAME', dest='game_tips',
                    help='PCGamingWiki, Game-db and HowLongToBeat facts for a game, plus '
                         'protongen tuning, ProtonDB tier, Steam Deck / anti-cheat status '
                         'and fitting recipes where Proton is (slug, steam-<appid> or '
                         'Heroic slug)')
    g5.add_argument('--perf', nargs='+', metavar=('SLUG', 'KEY=VALUE'),
                    help='Performance switches for a game: fps=60 mode=game-performance|'
                         'gamemoderun|off mangohud=on|off wayland=on|off hidraw=on|off '
                         'upscaler=off|fsr4|optiscaler gamescope=WxH[@R][,fsr][,fullscreen]'
                         '[,render=WxH]|off (just the slug: show them)')
    g5.add_argument('--repack-feed', action='store_true', dest='repack_feed',
                    help="Check FitGirl's feed for newer repacks of installed games "
                         "(fetched at most every 6 h; --refresh forces it)")
    g5.add_argument('--repack-index', action='store_true', dest='repack_index',
                    help="Sync FitGirl's whole catalogue and show which wishlist games have "
                         "a repack (incremental, at most every 6 h; --refresh forces it)")
    g5.add_argument('--repack-catalogue', action='store_true', dest='repack_catalogue',
                    help="List every repack in the local catalogue, grouped by game, with what you "
                         "wishlist, own or run (from the last --repack-index; --json for the app)")
    g5.add_argument('--repack-page', metavar='SLUG', dest='repack_page',
                    help="Internal (used by the app): a repack's sizes and where a grab would download it")
    g5.add_argument('--repack-grab', metavar='SLUG', dest='repack_grab',
                    help="Send a FitGirl repack's magnet link to your torrent client "
                         "(--auto-install installs it when done; --appid tags the wishlist game)")
    g5.add_argument('--appid', metavar='APPID', help='Internal (used by the app): with --repack-grab, the wishlist game')
    g5.add_argument('--repack-reject', nargs='+', metavar=('APPID', 'SLUG'), dest='repack_reject',
                    help="Internal (used by the app): that repack isn't this wishlist game (no SLUG: undo)")
    g5.add_argument('--store-info', metavar='GAME', dest='store_info',
                    help='Steam store facts for a game: trailers, reviews, metacritic, '
                         'similar games (cached)')
    g5.add_argument('--game-facts', action='store_true', dest='game_facts',
                    help="Studio, year, genres, modes, release status and play length for "
                         "every library game with a Steam store id, from cached store and "
                         "HowLongToBeat data (--refresh also fetches what's missing, at most "
                         "40 per hour)")
    g5.add_argument('--fill', type=int, metavar='N', dest='facts_fill',
                    help='Internal (used by the app): with --game-facts, fetch at most N '
                         'missing facts per site first')
    g5.add_argument('--torrent-add', metavar='MAGNET|FILE', dest='torrent_add',
                    help='Hand a magnet link or .torrent to your torrent client '
                         '(config [torrent]); --auto-install installs it once downloaded')
    g5.add_argument('--auto-install', action='store_true', dest='auto_install',
                    help='With --torrent-add: install the repack when the download finishes')
    g5.add_argument('--torrent-auto-install', nargs=2, metavar=('HASH', 'on|off'),
                    dest='torrent_auto_install',
                    help="Turn \"install when it finishes\" on or off for a download Nexus added")
    g5.add_argument('--torrents', action='store_true',
                    help='Downloads added from Nexus, as your torrent client sees them')
    g5.add_argument('--all', action='store_true',
                    help='With --torrents: every torrent in the client, not just Nexus\'s')
    g5.add_argument('--no-client', action='store_true', dest='no_client',
                    help='Internal (used by the app): with --torrents --all, only the store '
                         'installs, without contacting the torrent client')
    g5.add_argument('--torrent-pause', nargs='+', metavar='HASH', dest='torrent_pause',
                    help='Pause torrents in your client')
    g5.add_argument('--torrent-queue', nargs=2, metavar=('WHERE', 'HASH'),
                    dest='torrent_queue',
                    help="Internal (used by the app): move a download in your client's queue, "
                         "WHERE is top, up, down or bottom")
    g5.add_argument('--torrent-while-playing', choices=('start', 'end', 'sync'),
                    dest='torrent_while_playing',
                    help="Internal (used by the app and the agent): slow the torrent client "
                         "while a game runs, if you turned that on; sync looks at what runs")
    g5.add_argument('--torrent-resume', nargs='+', metavar='HASH', dest='torrent_resume',
                    help='Resume torrents in your client')
    g5.add_argument('--torrent-remove', nargs='+', metavar='HASH', dest='torrent_remove',
                    help='Remove torrents from your client (--delete-data also deletes the files)')
    g5.add_argument('--delete-data', action='store_true', dest='delete_data',
                    help='With --torrent-remove: delete the downloaded files too')
    g5.add_argument('--torrent-test', action='store_true', dest='torrent_test',
                    help='Check that Nexus can talk to your torrent client')
    g5.add_argument('--torrent-detect', action='store_true', dest='torrent_detect',
                    help=argparse.SUPPRESS)
    g5.add_argument('--torrent-done', metavar='HASH', dest='torrent_done',
                    help=argparse.SUPPRESS)
    g5.add_argument('--torrent-forget', metavar='HASH', dest='torrent_forget',
                    help="Stop following a download (the client keeps it)")
    g5.add_argument('--torrent-clear-history', nargs='+', metavar='HASH',
                    dest='torrent_clear_history',
                    help="Internal (used by the app): hide finished downloads from the "
                         "Downloads page's Done recently (files and games stay)")
    g5.add_argument('--check-repack', metavar='DIR', dest='check_repack',
                    help="Look a repack folder over before installing it (extra programs, "
                         "disguised names, what the installer runs); --clamav also scans it")
    g5.add_argument('--ignore-safety', action='store_true', dest='ignore_safety',
                    help="Install a repack even when --check-repack's look says it's tampered")
    g5.add_argument('--clamav', action='store_true',
                    help='With --check-repack: scan the small files with ClamAV')
    g5.add_argument('--history', action='store_true',
                    help='Play sessions: the last 12 weeks, this year in review and (--json) '
                         'sessions per game')
    g5.add_argument('--insights', action='store_true',
                    help="Internal: local numbers for Home's widgets from your play history and "
                         "library (--json); nothing leaves the machine")
    g5.add_argument('--notify-test', action='store_true', dest='notify_test',
                    help='Send a test push to the phone targets in config [notify]')
    g5.add_argument('--apply-recipe', nargs=2, metavar=('SLUG', 'RECIPE'), dest='apply_recipe',
                    help="Merge one of protongen's recipes into a game's launch options")
    g5.add_argument('--explain-log', metavar='SLUG', dest='explain_log',
                    help="Explain a game's latest log with protongen's local AI (if enabled)")
    g8 = parser.add_argument_group('background agent')
    g8.add_argument('--agent', action='store_true',
                    help="Run in the background: watch downloads and the torrent client, "
                         "keep the FitGirl feed fresh, send alerts (the systemd service "
                         "runs this)")
    g8.add_argument('--agent-enable', action='store_true', dest='agent_enable',
                    help='Install and start the background agent as a systemd user service')
    g8.add_argument('--agent-disable', action='store_true', dest='agent_disable',
                    help='Stop the background agent and turn the service off')
    g8.add_argument('--agent-status', action='store_true', dest='agent_status',
                    help="Whether the background agent is installed and running")
    g8.add_argument('--check-alerts', action='store_true', dest='check_alerts',
                    help="Check wishlist lows/sales, repack updates and GE-Proton now and "
                         "push what's new (config [alerts]); --dry-run lists without sending")
    g8.add_argument('--dry-run', action='store_true', dest='dry_run', help=argparse.SUPPRESS)
    g6 = parser.add_argument_group('news (experimental)')
    g6.add_argument('--news', action='store_true',
                    help='Gaming news: Linux gaming feeds, Proton releases, Steam news for '
                         'your installed games (cached an hour; --refresh to bypass)')
    g6.add_argument('--news-add-feed', nargs='+', metavar=('URL', 'NAME'), dest='news_add',
                    help='Add an RSS/Atom feed to the News page')
    g6.add_argument('--news-source', nargs=2, metavar=('NAME', 'on|off'), dest='news_source',
                    action='append',
                    help='Switch a news source on or off: a source id (see the News page), '
                         '"steam" (news for your games) or "proton" (releases)')
    g6.add_argument('--news-remove-feed', metavar='URL', dest='news_remove',
                    help='Remove a feed you added')
    g7 = parser.add_argument_group('Game-db (wishlist deals, releases, backlog)')
    g7.add_argument('--gamedb', action='store_true',
                    help='Everything from Game-db: deals, upcoming releases, backlog '
                         '(cached 45 min; --refresh to bypass)')
    g7.add_argument('--deals', action='store_true',
                    help='Wishlist games on sale, closest to their all-time low first')
    g7.add_argument('--upcoming', action='store_true',
                    help='Unreleased wishlist games with a release countdown')
    g7.add_argument('--backlog', action='store_true',
                    help="Backlog progress and tonight's picks from your owned games")
    g7.add_argument('--time', choices=('lt1h', '1to3', '3plus', 'long'), default='1to3',
                    help='With --backlog: how long you have to play (default 1to3)')
    g7.add_argument('--gamedb-lookup', nargs='+', metavar='APPID', dest='gamedb_lookup',
                    help='Cached Game-db info (price, HLTB, release) for Steam appids; '
                         'never hits the network')
    g7.add_argument('--gamedb-sync', action='store_true', dest='gamedb_sync',
                    help='Sync game details (ProtonDB, play length, reviews) for your library '
                         'and wishlist from Game-db, at most every 6 h (--refresh: now); '
                         'also uploads play sessions and your Heroic library when those '
                         'are switched on')
    g7.add_argument('--gamedb-delete-sessions', action='store_true',
                    dest='gamedb_delete_sessions',
                    help='Delete every play session this Game-db account got from Nexus')
    g7.add_argument('--freebies', action='store_true',
                    help='Free games to claim now (Epic, Steam, GOG, itch.io, DRM-free) from '
                         'GamerPower; needs no Game-db (cached 2 h; --refresh to bypass)')
    g9 = parser.add_argument_group('Steam friends')
    g9.add_argument('--friends', action='store_true',
                    help="Your Steam friends: who plays what now and who owns which game "
                         "(needs a Steam Web API key; cached, stale parts refreshed; "
                         "--refresh asks Steam now; --json for the app)")
    g9.add_argument('--presence', action='store_true',
                    help="With --friends: refresh only who is playing what (names and "
                         "presence, at most once a minute); the friends list and owned "
                         "games stay as cached")
    g10 = parser.add_argument_group('Stores')
    stores = sorted(STORES)
    g10.add_argument('--store-sign-in', metavar='STORE', choices=stores, dest='store_sign_in',
                     help="Sign in to a store (" + ', '.join(stores) + "): open the address "
                          "--store-sign-in-url prints, sign in, then paste the address or code "
                          "the store's page ends on, on stdin; never as an argument")
    g10.add_argument('--store-sign-in-url', metavar='STORE', choices=stores,
                     dest='store_sign_in_url',
                     help="Print a store's sign-in page address")
    g10.add_argument('--store-sign-out', metavar='STORE', choices=stores, dest='store_sign_out',
                     help="Forget a store's sign-in and its game list")
    g10.add_argument('--store-sync', metavar='STORE', choices=stores, dest='store_sync',
                     help='Read the games your store account owns (shown with Show owned)')
    g10.add_argument('--store-status', metavar='STORE', choices=stores, dest='store_status',
                     help='Whether a store is signed in, how many games and when they were read; '
                          'never asks the store')
    g10.add_argument('--store-install', metavar='STORE:ID', dest='store_install',
                     help="Internal (used by the app): install a store game (gog:<id>)")
    g10.add_argument('--platform', choices=('auto', 'linux', 'windows'), default='auto',
                     dest='platform',
                     help="Internal (used by the app): with --store-install, which build "
                          "(auto follows [gog] prefer_native)")
    g10.add_argument('--dlc', metavar='all|none|ID,ID', dest='dlc', default='all',
                     help="Internal (used by the app): with --store-install, which owned DLC "
                          "to install with the game (default all)")
    g10.add_argument('--store-dlc', metavar='STORE:ID', dest='store_dlc',
                     help="Internal (used by the app): an installed store game's DLC: --list "
                          "(with --json) says which are installed, --add and --remove change them")
    g10.add_argument('--add', metavar='ID,ID', dest='add_dlc',
                     help="Internal (used by the app): with --store-dlc, DLC to install")
    g10.add_argument('--remove', metavar='ID,ID', dest='remove_dlc',
                     help="Internal (used by the app): with --store-dlc, DLC to remove")
    g10.add_argument('--store-update', metavar='STORE:ID', dest='store_update',
                     help="Internal (used by the app): bring an installed store game to the "
                          "store's newest build, fetching only what changed")
    g10.add_argument('--store-verify', metavar='STORE:ID', dest='store_verify',
                     help="Internal (used by the app): check an installed store game's files "
                          "and fetch again the damaged or missing ones")
    g8 = parser.add_argument_group('bug reports')
    g8.add_argument('--report-pending', action='store_true', dest='report_pending',
                    help='List the crash reports waiting to be reported (a native crash '
                         'left by a closed window becomes one now)')
    g8.add_argument('--report-collect', action='store_true', dest='report_collect',
                    help='Gather a scrubbed report draft about this machine (and --crash ID, '
                         '--game SLUG, --log-file FILE); prints its id')
    g8.add_argument('--crash', metavar='ID', dest='report_crash',
                    help='With --report-collect: the crash report to include')
    g8.add_argument('--game', metavar='SLUG', dest='report_game',
                    help="With --report-collect: the game whose run went wrong (its name "
                         "is only shown with --with-game)")
    g8.add_argument('--log-file', metavar='FILE', dest='report_log_file',
                    help='With --report-collect: a log whose last 50 lines go in, scrubbed')
    g8.add_argument('--report-preview', metavar='DRAFT', dest='report_preview',
                    help='Print the exact issue text of a report draft')
    g8.add_argument('--report-url', metavar='DRAFT', dest='report_url',
                    help="Print the prefilled GitHub issue link for a report draft (a long "
                         "report is printed too, to paste)")
    g8.add_argument('--report-send', metavar='DRAFT', dest='report_send',
                    help='Send a report draft anonymously through the Nexus reports relay '
                         '(no GitHub account needed; it waits in a private inbox first)')
    g8.add_argument('--report-status', action='store_true', dest='report_status',
                    help='Say whether the reports relay is taking reports')
    g8.add_argument('--report-sent', action='store_true', dest='report_sent',
                    help='List the reports sent anonymously from this computer and their '
                         'state (waiting for review, #N open, fixed in X)')
    g8.add_argument('--report-sent-remove', metavar='ID', dest='report_sent_remove',
                    help='Drop one report from that list')
    g8.add_argument('--report-refresh', action='store_true', dest='report_refresh',
                    help="Ask the relay what became of the sent reports (at most once a "
                         "day; off with [updates] check = false or [report] relay = false)")
    g8.add_argument('--report-similar', metavar='DRAFT', dest='report_similar',
                    help="Name a public issue with the same crash signature as a draft")
    g8.add_argument('--contact', metavar='NAME', dest='report_contact',
                    help='With --report-send: your GitHub username, kept in the private '
                         'inbox only (optional)')
    g8.add_argument('--mention-me', action='store_true', dest='report_mention_me',
                    help='With --report-send --contact: put @NAME on the public issue')
    g8.add_argument('--report-dismiss', metavar='ID', dest='report_dismiss',
                    help='Forget one crash report')
    g8.add_argument('--exclude', metavar='GROUP[,GROUP]', action='append',
                    dest='report_exclude',
                    help='With --report-preview/-url/-send: leave these groups out '
                         '(an empty value includes every group, the Proton log too)')
    g8.add_argument('--remove-line', metavar='N', action='append', dest='report_remove_line',
                    help='With --report-preview/-url/-send: blank this numbered line '
                         '(repeat, or N,M)')
    g8.add_argument('--with-game', action='store_true', dest='report_with_game',
                    help="With --report-preview/-url/-send: include the game's name")
    g8.add_argument('--describe', metavar='TEXT', dest='report_describe',
                    help='With --report-preview/-url/-send: what happened, in your words')
    gs = parser.add_argument_group('install count (opt-in, anonymous)')
    gs.add_argument('--stats-ping', action='store_true', dest='stats_ping',
                    help='Internal (used by the app): count this install if [stats] count '
                         'is on and today, this week or this month is not counted yet')
    gs.add_argument('--stats-preview', action='store_true', dest='stats_preview',
                    help='Show exactly what the anonymous install count sends, even while '
                         'it is off')
    gs.add_argument('--stats-sent', action='store_true', dest='stats_sent',
                    help='List the install-count pings sent from this computer (the last '
                         '100), newest first')
    _hide_unavailable(parser)
    return parser


# Options for things only Linux has (nexus.features), by feature. Where the
# feature is off they're left out of --help, and passing one anyway is a
# clear refusal, not a traceback. The parser still knows them all, so code
# reading args.<dest> doesn't change.
GATED = {
    'proton': ('try_proton', 'set_proton', 'list_protons', 'protons', 'proton_releases',
               'proton_install', 'proton_remove', 'proton_migrate', 'protondb', 'prefix_tool',
               'check_integrity'),
    'launch_profiles': ('set_launch', 'apply_launch', 'try_env', 'try_unset', 'try_wrapper',
                        'try_place',
                        'keep_try', 'base_profile', 'set_base', 'base_perf', 'base_edit',
                        'base_new_games', 'follow_base', 'reset_to_base', 'apply_base_all',
                        'use_base_profile', 'protongen_default', 'use_protongen_default',
                        'this_pc', 'this_pc_set', 'base_seen',
                        'steam_base', 'steam_base_status', 'steam_base_flush'),
    'perf': ('perf', 'benchmark', 'bench_results'),
    'protongen': ('from_protongen', 'apply_recipe'),
    'compatdata': ('clean_orphan', 'orphans'),
    'btrfs': ('snapshots', 'snapshot', 'rollback', 'delete_snapshot', 'snapshots_enable'),
    'sunshine': ('sunshine', 'remove_sunshine'),
    'pause': ('pause', 'resume', 'pause_toggle'),
    'git_update': ('update_prepare', 'update_apply'),
}
_FEATURE_OF = {dest: f for f, dests in GATED.items() for dest in dests}


def _unavailable(parser) -> list:
    return [a for a in parser._actions
            if a.dest in _FEATURE_OF and not features.has(_FEATURE_OF[a.dest])]


def _hide_unavailable(parser) -> None:
    for a in _unavailable(parser):
        a.help = argparse.SUPPRESS


def _refuse_unavailable(parser, args) -> None:
    for a in _unavailable(parser):
        if getattr(args, a.dest) != a.default:
            where = "on Windows" if platform.OS_NAME == 'windows' else "here (NEXUS_FEATURES)"
            print(f"{a.option_strings[0]} isn't available {where}.", file=sys.stderr)
            sys.exit(2)


def _saves_source(slug: str):
    """Where `slug`'s saves are (savedata.save_source): a managed game, or a
    Steam library game by `steam-<appid>`. None: nothing Nexus can back up."""
    entry = registry_get(slug)
    if entry:
        return save_source(entry)
    m = re.fullmatch(r'steam-([0-9]+)', slug)
    return steam_save_source(m.group(1)) if m and features.has('compatdata') else None


def _no_saves_source(slug: str) -> None:
    print(f"'{slug}' is not a game Nexus manages (or a Steam game) with saves to find",
          file=sys.stderr)
    sys.exit(1)


def _cmd_restore_saves(args, install_base):
    """--restore-saves SLUG [--from NAME]: put the newest save backup back, or
    the named one. What is there now is kept first (PRE_RESTORE), so a restore never loses progress, and
    if it can't be kept nothing is overwritten."""
    slug = args.restore_saves
    src = _saves_source(slug)
    if src is None:
        _no_saves_source(slug)
    name = args.from_backup
    latest = latest_save_backup(slug) if name is None else find_save_backup(slug, name)
    if latest is None:
        print(f"No save backup found for '{slug}'" + (f" called {name!r}" if name else ''))
        sys.exit(1)
    if is_manifest_backup(latest):
        if src.entry is not None:
            kept = set(source_files(src))
            before = backup_manifest_saves(slug, src.base, src.entry, src.folders,
                                           suffix=PRE_RESTORE, system=src.system,
                                           scan_pfx=src.pfx if src.prefix is not None else None)
        elif src.pfx is not None:          # a prefix game, index unavailable: the scan keeps them
            kept = set(source_files(src._replace(kind='prefix')))
            before = backup_prefix_saves(slug, src.prefix, suffix=PRE_RESTORE)
        else:
            print(f"{src.why or NO_SAVE_PATHS}, so it can't keep the current ones first. "
                  f"Nothing was restored.", file=sys.stderr)
            sys.exit(1)
        restore = lambda: restore_manifest_saves(slug, src.folders, src.base,         # noqa: E731
                                                 kept, latest)
        where = ''
    elif src.pfx is not None:                      # copied out of a Wine prefix
        before = backup_prefix_saves(slug, src.prefix, suffix=PRE_RESTORE)
        restore = lambda: restore_prefix_saves(slug, src.pfx, latest)            # noqa: E731
        where = f" into {src.pfx}"
    else:
        print(f"The save backup {latest.name} came from a Wine prefix; Nexus can't "
              f"tell where those files go for this game.", file=sys.stderr)
        sys.exit(1)
    if before and before[2]:
        _report_failed_copies(before[2], "current save file(s)")
        print("Nothing was restored, so nothing was overwritten.", file=sys.stderr)
        sys.exit(1)
    if before:
        print(f"Kept the current saves ({before[1]} file(s)) in {before[0]}")
    n, failed = restore() or (0, [])
    print(f"Restored {n} save file(s) from {latest.name}{where}")
    if failed:
        _report_failed_copies(failed, "save file(s)")
        sys.exit(1)
    sys.exit(0)


def _cmd_save_backups(args, install_base):
    """--save-backups SLUG: what --restore-saves can put back (w-293)."""
    slug = args.save_backups
    rows = save_backups(slug)
    if args.json:
        print(json.dumps({'slug': slug, 'backups': rows}))
        sys.exit(0)
    kinds = {'auto': 'after playing', 'manual': 'made by you',
             'before-restore': 'before a restore'}
    for r in rows:
        print(f"{r['name']:32}  {kinds[r['kind']]:16}  {r['files']} file(s), "
              f"{r['size'] / 1e6:.1f} MB")
    if not rows:
        print(f"No save backup found for '{slug}'")
    sys.exit(0)


def _cmd_send_store_playtime():
    """--send-store-playtime (internal, w-261): one flush of the queue."""
    from nexus import storeplaytime
    r = storeplaytime.flush()
    print(f"Sent {r['sent']} session(s); {r['kept']} wait, {r['dropped']} dropped")
    sys.exit(0)


def _cmd_backup_saves(args, install_base):
    """--backup-saves SLUG: a save backup now (w-194), as --uninstall
    --save-backup takes one: where the Ludusavi index says (a Windows or
    native install, a Wine prefix, a Steam game's compatdata), else from the
    Wine prefix by scanning it."""
    slug = args.backup_saves
    auto = getattr(args, 'auto_backup', False)
    if auto and not load_config().get('auto_save_backup', True):
        print("Automatic save backups are off ([saves] auto_backup).")
        sys.exit(0)
    src = _saves_source(slug)
    if src is None:
        _no_saves_source(slug)
    if src.kind is None:
        print(f"{src.why or NO_SAVE_PATHS}. Nothing was backed up.", file=sys.stderr)
        sys.exit(0 if auto else 1)
    fingerprint = saves_fingerprint(source_files(src))
    if auto and fingerprint and fingerprint == last_fingerprint(slug):
        print(f"Saves unchanged since the last backup of '{slug}'. Nothing was backed up.")
        sys.exit(0)
    result = backup_source(slug, src, suffix=AUTO if auto else '')
    if not result:
        print(f"No save files found for '{slug}'. Nothing was backed up.")
        sys.exit(0 if auto else 1)
    backup_dir, count, failed = result
    print(f"Backed up {count} save file(s) to {backup_dir}")
    if failed:
        _report_failed_copies(failed, "save file(s)")
        sys.exit(1)
    remember_fingerprint(slug, fingerprint)
    if auto:
        for d in prune_auto_backups(slug):
            print(f"Removed an older automatic backup: {d.name}")
    sys.exit(0)


def _cmd_launch_via(args, install_base):
    slug, via = args.launch_via
    if via not in ('steam', 'nexus'):
        print("--launch-via takes steam or nexus", file=sys.stderr)
        sys.exit(2)
    cmd_launch_via(require_slug(slug, '--launch-via'), via)
    sys.exit(0)


def _cmd_pause(args, install_base):
    target = args.pause or args.resume or args.pause_toggle or None
    cmd_pause(require_slug(target, '--pause') if target else None,
              'pause' if args.pause else 'resume' if args.resume else 'toggle')
    sys.exit(0)


def _cmd_remove_heroic(args, install_base):
    use_logger(Logger())
    remove_heroic_entry(args.remove_heroic,
                        exe=(registry_get(args.remove_heroic) or {}).get('exe'))
    sys.exit(0)


def _cmd_gamedb_lookup(args, install_base):
    from nexus import gamedb
    ids = [int(a) for a in args.gamedb_lookup if a.isdigit()]
    print(json.dumps({str(k): v for k, v in gamedb.lookup(ids).items()}))
    sys.exit(0)


def _cmd_gamedb_sync(args, install_base):
    from nexus import gamedb, gamedb_upload
    res = gamedb.sync_games(force=args.refresh)
    ups = gamedb_upload.upload_all()
    if args.json:
        print(json.dumps({**res, 'uploads': ups}))
    elif res['status'] == 'failed':
        print(f"Game-db: {res['error']['message']}", file=sys.stderr)
    elif res['status'] == 'off':
        print("Game-db game details are off (not set up, switched off, or the server "
              "doesn't offer them).")
    else:
        print(f"Game-db: {res['count']} games ({res['status']}"
              + (f", {res['changed']} changed, {res['removed']} removed"
                 if res['status'] == 'synced' else '') + ")")
    for what, r in ups.items() if not args.json else ():
        if r['status'] == 'uploaded':
            print(f"Game-db {what}: sent {r['sent']}")
        # The library upload is on by default: a read-only token just skips
        # it quietly. Sessions are opt-in, so their scope hint is shown.
        elif (r['status'] == 'failed' or r['status'] == 'read_only' and what != 'library') \
                and r.get('error'):
            print(f"Game-db {what}: {r['error']['message']}", file=sys.stderr)
    sys.exit(1 if res['status'] == 'failed' else 0)


def _cmd_gamedb_delete_sessions(args, install_base):
    from nexus import gamedb, gamedb_upload
    try:
        res = gamedb_upload.delete_sessions()
    except gamedb.GameDbError as e:
        if args.json:
            print(json.dumps({'error': {'kind': e.kind, 'message': str(e)}}))
        else:
            print(f"Game-db: {e}", file=sys.stderr)
        sys.exit(2 if e.kind == 'config' else 1)
    if args.json:
        print(json.dumps(res))
    else:
        print(f"Deleted {res['deleted']} play session{'s' * (res['deleted'] != 1)} "
              "from Game-db.")
    sys.exit(0)


def _cmd_move_targets(args, install_base):
    rows = move_targets(install_base)
    if args.json:
        print(json.dumps({'targets': rows}))
        return
    for r in rows:
        print(f"  {r['path']}  ({r['free'] / 1e9:.0f} GB free)")


def _cmd_notify_test(args, install_base):
    from nexus import notify
    if not notify.configured():
        print("Nothing to send to: set [notify] ntfy = \"https://…\" and/or "
              "kdeconnect = true in config.toml.", file=sys.stderr)
        sys.exit(1)
    errs = notify.push("Nexus", "Test notification — pushes work.")
    for e in errs:
        print(f"  [!] {e}", file=sys.stderr)
    print("Sent." if not errs else "Some targets failed.")
    sys.exit(1 if errs else 0)


def _cmd_orphans(args, install_base):
    orphans = find_orphan_compatdata(install_base)
    rows = [{**o, 'path': str(o['path'])} for o in orphans]
    if args.json:
        print(json.dumps({'orphans': rows}))
    else:
        for o in rows:
            print(f"  {o['path']}  {o['size_bytes'] / 1e9:.2f} GB  ({o['reason']})"
                  + ("  SAVE DATA?" if o['has_savedata'] else ''))
    sys.exit(0)


def _cmd_update_fetch(args, install_base):
    """The app's Update button (installed Windows edition, AppImage): the newer
    release's Setup exe or AppImage into the cache, checked against its SHA256SUMS.
    Progress as `download` events, then `update-ready` {version, path,
    sha256} for "Restart to update". The release comes from the update
    check's daily cache, never from the command line."""
    from nexus import updates
    rel = updates.available()
    if not rel:
        print("[!] No newer Nexus release to download.")
        sys.exit(1)
    print(f"[1/2] Downloading Nexus {rel['version']}")
    seen = [0.0]

    def progress(done, total):
        now = time.monotonic()
        if now - seen[0] >= 0.25 or (total and done >= total):
            seen[0] = now
            emit_event('download', {'done': done, 'total': total})
    try:
        path, digest = updates.fetch(rel, progress)
    except updates.UpdateError as e:
        print(f"[!] {e}")
        sys.exit(1)
    print(f"[2/2] Checked against {updates.SUMS}: {path.name}")
    emit_event('update-ready', {'version': rel['version'], 'path': str(path),
                                'sha256': digest})
    sys.exit(0)


def _cmd_apply_launch(args, install_base):
    config = load_config()
    slugs = (sorted(load_registry()['games']) if args.apply_launch == 'all'
             else [args.apply_launch])
    for slug in slugs:
        cmd_apply(slug, config)
    sys.exit(0)


# Every command flag and what runs for it, checked in this order: the first
# flag given wins, so the order is part of the behaviour. A row is (dest, or a
# test of the parsed args; handler(args, install_base)). nexus-cli exits 0
# after a handler unless the handler exits itself (a few pass on their own
# status with sys.exit). With no command flag, the args name a repack to
# install (cmd_install).
COMMANDS = (
    ('report_pending', lambda a, base: cmd_report_pending(a.json)),
    ('report_collect', lambda a, base: cmd_report_collect(a)),
    ('report_preview', lambda a, base: cmd_report_preview(a)),
    ('report_url', lambda a, base: cmd_report_url(a)),
    ('report_send', lambda a, base: cmd_report_send(a)),
    ('report_status', lambda a, base: cmd_report_status(a.json)),
    ('report_sent', lambda a, base: cmd_report_sent(a.json)),
    ('report_sent_remove', lambda a, base: cmd_report_sent_remove(a.report_sent_remove, a.json)),
    ('report_refresh', lambda a, base: cmd_report_refresh(a.json)),
    ('report_similar', lambda a, base: cmd_report_similar(a.report_similar, a.json)),
    ('report_dismiss', lambda a, base: cmd_report_dismiss(a.report_dismiss, a.json)),
    ('stats_ping', lambda a, base: cmd_stats_ping(a.json)),
    ('stats_preview', lambda a, base: cmd_stats_preview(a.json)),
    ('stats_sent', lambda a, base: cmd_stats_sent(a.json)),
    ('list_steam_accounts', lambda a, base: cmd_list_steam_accounts()),
    ('doctor', lambda a, base: cmd_doctor(base, as_json=a.json)),
    ('setup_facts', lambda a, base: cmd_setup_facts(base, as_json=a.json)),
    ('prune', lambda a, base: sys.exit(cmd_prune(yes=a.yes, as_json=a.json))),
    (lambda a: a.repair_launchers is not None,
     lambda a, base: cmd_repair_launchers(base, load_config(), a.repair_launchers or None)),
    ('store_dlc', lambda a, base: cmd_store_dlc(a, base)),
    ('list', lambda a, base: cmd_list(base, as_json=a.json, compute_sizes=a.sizes)),
    ('reindex', lambda a, base: cmd_reindex(base)),
    ('scan', lambda a, base: cmd_scan(resolve_scan_dirs(a.scan_dir), as_json=a.json)),
    ('detect', lambda a, base: cmd_detect(Path(a.detect).expanduser(), a.name, base)),
    ('achievements', lambda a, base: sys.exit(cmd_achievements(a.achievements, a.json))),
    ('trash_repack_dir',
     lambda a, base: sys.exit(cmd_trash_repack(Path(a.trash_repack_dir).expanduser()))),
    ('discard_incomplete',
     lambda a, base: sys.exit(cmd_discard_incomplete(base, a.discard_incomplete))),
    ('make_room', lambda a, base: cmd_make_room(base, a.make_room, a.keep, a.json)),
    ('uninstall',
     lambda a, base: cmd_uninstall(base, a.uninstall, yes=a.yes, save_backup=a.save_backup,
                                    remove_snapshots=a.remove_snapshots)),
    ('restore_saves', _cmd_restore_saves),
    ('save_backups', _cmd_save_backups),
    ('backup_saves', _cmd_backup_saves),
    ('check_integrity',
     lambda a, base: cmd_check_integrity(a.check_integrity, rebaseline=a.rebaseline)),
    ('clean_orphan', lambda a, base: cmd_clean_orphan_compatdata(base, a.clean_orphan, yes=a.yes)),
    ('add_steam',
     lambda a, base: add_existing_to_steam(Path(a.add_steam), a.name, a, load_config())),
    ('launch_via', _cmd_launch_via),
    (lambda a: a.pause or a.resume or a.pause_toggle is not None, _cmd_pause),
    ('stop', lambda a, base: cmd_stop(a.stop)),
    ('benchmark',
     lambda a, base: cmd_benchmark(base, require_slug(a.benchmark, '--benchmark'), a.bench_seconds, a.bench_delay)),
    ('bench_results',
     lambda a, base: cmd_bench_results(require_slug(a.bench_results, '--bench-results'), a.json)),
    (lambda a: a.sunshine or a.remove_sunshine,
     lambda a, base: cmd_sunshine(a.sunshine or a.remove_sunshine, remove=bool(a.remove_sunshine))),
    ('launch', lambda a, base: cmd_launch(base, a.launch, force=a.force, wait=a.wait,
                                          try_proton=a.try_proton, try_env=a.try_env,
                                          try_unset=a.try_unset, try_wrapper=a.try_wrapper,
                                          try_place=a.try_place, as_json=a.json,
                                          from_steam=a.from_steam)),
    ('move', lambda a, base: sys.exit(cmd_move(base, a.move[0], a.move[1], a.json))),
    ('move_targets', _cmd_move_targets),
    ('import_path', lambda a, base: cmd_import(a, base)),
    ('add_exe', lambda a, base: cmd_add_exe(a, base)),
    ('export_settings', lambda a, base: sys.exit(cmd_export_settings(
        a.export_settings, a.with_art, a.with_secrets, a.json))),
    ('import_settings', lambda a, base: sys.exit(cmd_import_settings(
        a.import_settings, a.dry_run, a.json))),
    (lambda a: a.snapshots or a.snapshot or a.rollback or a.delete_snapshot
                or a.snapshots_enable, lambda a, base: sys.exit(cmd_snapshots(base, a))),
    ('steam', lambda a, base: cmd_add_steam(a.steam, load_config())),
    ('remove_steam', lambda a, base: remove_steam_shortcut(a.remove_steam)),
    ('heroic', lambda a, base: cmd_add_heroic(a.heroic, load_config())),
    ('remove_heroic', _cmd_remove_heroic),
    ('refetch_art', lambda a, base: cmd_refetch_art(a.refetch_art, load_config())),
    ('art_variants',
     lambda a, base: cmd_art_variants(a.art_variants, a.kind, max(0, a.page), a.json)),
    ('sgdb_search', lambda a, base: cmd_sgdb_search(a.sgdb_search, a.json)),
    ('folder_cover', lambda a, base: cmd_folder_cover(a.folder_cover, a.json)),
    ('set_sgdb', lambda a, base: cmd_set_sgdb(a.set_sgdb, a.sgdb_gid, a.sgdb_name, a.reset)),
    ('set_art', lambda a, base: cmd_set_art(a.set_art, a.kind, a.url, a.reset)),
    ('fill_art', lambda a, base: cmd_fill_art(base, a.json, a.if_stale)),
    ('news', lambda a, base: cmd_news(a.refresh, a.json)),
    ('news_add',
     lambda a, base: cmd_news_feed('add', a.news_add[0], ' '.join(a.news_add[1:]) or None)),
    ('news_remove', lambda a, base: cmd_news_feed('remove', a.news_remove, None)),
    ('news_source', lambda a, base: cmd_news_source(a.news_source)),
    ('gamedb', lambda a, base: cmd_gamedb('all', a.refresh, a.json, a.time)),
    ('deals', lambda a, base: cmd_gamedb('deals', a.refresh, a.json, a.time)),
    ('upcoming', lambda a, base: cmd_gamedb('upcoming', a.refresh, a.json, a.time)),
    ('backlog', lambda a, base: cmd_gamedb('backlog', a.refresh, a.json, a.time)),
    ('freebies', lambda a, base: cmd_freebies(a.refresh, a.json)),
    ('gamedb_lookup', _cmd_gamedb_lookup),
    ('friends', lambda a, base: cmd_friends(a.refresh, a.json, a.presence)),
    ('store_sign_in', lambda a, base: cmd_store_sign_in(a.store_sign_in, a.json)),
    ('store_sign_in_url', lambda a, base: cmd_store_sign_in_url(a.store_sign_in_url, a.json)),
    ('store_sign_out', lambda a, base: cmd_store_sign_out(a.store_sign_out, a.json)),
    ('store_sync', lambda a, base: cmd_store_sync(a.store_sync, a.json, a, base)),
    ('store_status', lambda a, base: cmd_store_status(a.store_status, a.json)),
    ('store_install', lambda a, base: cmd_store_install(a, base)),
    ('store_update', lambda a, base: cmd_store_update(a, base)),
    ('store_verify', lambda a, base: cmd_store_verify(a, base)),
    ('gamedb_sync', _cmd_gamedb_sync),
    ('gamedb_delete_sessions', _cmd_gamedb_delete_sessions),
    ('protondb', lambda a, base: cmd_protondb(a.protondb, a.refresh, a.json)),
    ('game_tips', lambda a, base: cmd_game_tips(a.game_tips, a.json)),
    ('perf',
     lambda a, base: cmd_perf(require_slug(a.perf[0], '--perf'), a.perf[1:], load_config())),
    ('repack_feed', lambda a, base: cmd_repack_feed(a.refresh, a.json)),
    ('repack_index', lambda a, base: cmd_repack_index(a.refresh, a.json)),
    ('repack_catalogue', lambda a, base: cmd_repack_catalogue(a.json)),
    ('repack_page', lambda a, base: cmd_repack_page(a.repack_page, a.json, base)),
    ('repack_grab',
     lambda a, base: cmd_repack_grab(a.repack_grab, a.appid, a.auto_install, a.json)),
    ('repack_reject', lambda a, base: cmd_repack_reject(a.repack_reject)),
    (lambda a: a.torrent_add or a.torrents or a.torrent_done or
                a.torrent_forget or a.torrent_clear_history or a.torrent_pause or a.torrent_resume or
                a.torrent_remove or a.torrent_queue or a.torrent_auto_install or a.torrent_while_playing or a.torrent_test or a.torrent_detect,
     lambda a, base: cmd_torrent(a, base)),
    ('check_repack', lambda a, base: cmd_check_repack(a.check_repack, a.json, a.clamav)),
    ('history', lambda a, base: cmd_history(a.json)),
    ('insights', lambda a, base: cmd_insights(a.json)),
    ('store_info', lambda a, base: cmd_store_info(a.store_info, a.json, a.refresh)),
    ('game_facts', lambda a, base: cmd_game_facts(a.refresh, a.json, a.facts_fill)),
    ('notify_test', _cmd_notify_test),
    ('agent', lambda a, base: sys.exit(cmd_agent(base))),
    ('agent_enable', lambda a, base: sys.exit(cmd_agent_enable(True, a.json))),
    ('agent_disable', lambda a, base: sys.exit(cmd_agent_enable(False, a.json))),
    ('agent_status', lambda a, base: cmd_agent_status(a.json)),
    ('check_alerts', lambda a, base: cmd_check_alerts(a.json, a.dry_run)),
    ('apply_recipe', lambda a, base: cmd_apply_recipe(*a.apply_recipe, load_config())),
    ('explain_log', lambda a, base: cmd_explain_log(a.explain_log)),
    ('protons', lambda a, base: cmd_protons(load_config(), a.json, a.refresh)),
    ('proton_releases', lambda a, base: cmd_proton_releases(a.refresh, a.json)),
    ('proton_install', lambda a, base: cmd_proton_install(a.proton_install, a.force)),
    ('proton_remove', lambda a, base: cmd_proton_remove(a.proton_remove, a.force, load_config())),
    ('proton_migrate', lambda a, base: cmd_proton_migrate(*a.proton_migrate, load_config())),
    ('cleanup_scan', lambda a, base: cmd_cleanup_scan(base, a.json)),
    ('cleanup', lambda a, base: cmd_cleanup(base, a.cleanup, a.forever, a.yes)),
    ('quarantine_restore', lambda a, base: cmd_quarantine_restore(a.quarantine_restore)),
    ('library', lambda a, base: cmd_library(base, as_json=a.json, owned=a.owned,
                                            every_copy=a.every_copy)),
    ('running', lambda a, base: cmd_running(base, a.json)),
    ('open_url', lambda a, base: cmd_open_url(a.open_url)),
    ('update_fetch', _cmd_update_fetch),
    ('update_prepare', lambda a, base: cmd_update_prepare()),
    ('update_apply', lambda a, base: cmd_update_apply(a.update_apply)),
    ('track_session', lambda a, base: cmd_track_session(*a.track_session)),
    ('send_store_playtime', lambda a, base: _cmd_send_store_playtime()),
    ('orphans', _cmd_orphans),
    ('list_protons', lambda a, base: cmd_list_protons(load_config(), as_json=a.json)),
    ('prefix_tool',
     lambda a, base: cmd_prefix_tool(a.prefix_tool[0], a.prefix_tool[1], load_config())),
    ('show_launch', lambda a, base: cmd_show_launch(a.show_launch, load_config(), as_json=a.json)),
    ('set_launch',
     lambda a, base: cmd_set_launch(a.set_launch[0], a.set_launch[1], load_config())),
    ('keep_try',
     lambda a, base: cmd_keep_try(a.keep_try, load_config(), a.try_env, a.try_unset,
                                  a.try_wrapper, a.try_place)),
    ('set_proton',
     lambda a, base: cmd_set_proton(a.set_proton[0], a.set_proton[1], load_config())),
    ('from_protongen', lambda a, base: cmd_from_protongen(a.from_protongen, load_config())),
    ('protongen_default',
     lambda a, base: cmd_protongen_default(a.protongen_default, load_config())),
    ('base_profile', lambda a, base: cmd_base_profile(a.json)),
    ('set_base', lambda a, base: cmd_set_base(a.set_base)),
    ('base_perf',
     lambda a, base: cmd_base_perf([] if a.base_perf == ['show'] else a.base_perf)),
    ('base_edit', lambda a, base: cmd_base_edit(a.try_env, a.try_unset, a.try_wrapper,
                                                a.try_place)),
    ('base_new_games', lambda a, base: cmd_base_new_games(a.base_new_games)),
    ('base_seen', lambda a, base: cmd_base_seen()),
    ('follow_base',
     lambda a, base: cmd_follow_base(a.follow_base[0], a.follow_base[1], load_config())),
    ('reset_to_base',
     lambda a, base: cmd_reset_to_base(a.reset_to_base[0], a.reset_to_base[1:], load_config())),
    ('apply_base_all', lambda a, base: cmd_apply_base_all(load_config(), a.json)),
    ('steam_base', lambda a, base: cmd_steam_base(*a.steam_base, force=a.force)),
    (lambda a: a.steam_base_status is not None,
     lambda a, base: cmd_steam_base_status(a.steam_base_status, a.json)),
    ('steam_base_flush', lambda a, base: cmd_steam_base_flush(a.json)),
    ('this_pc', lambda a, base: cmd_this_pc(a.json)),
    ('this_pc_set', lambda a, base: cmd_this_pc_set(a.this_pc_set)),
    ('apply_launch', _cmd_apply_launch),
    ('set_exe', lambda a, base: cmd_set_exe(a.set_exe[0], a.set_exe[1], load_config())),
    ('rename', lambda a, base: cmd_rename(a.rename[0], a.rename[1], load_config())),
)


def _main() -> None:
    if sys.argv[1:2] == [platform.QUIET_SETUP_ARG]:    # a silent install's elevated half
        sys.exit(platform.quiet_setup(sys.argv[2:]))
    if sys.argv[1:2] == [platform.ELEVATED_TOOLS_ARG]:  # a store install's redists, elevated
        from .install_win import elevated_tools
        sys.exit(elevated_tools(sys.argv[2:]))
    parser = build_parser()
    args = parser.parse_args()
    _refuse_unavailable(parser, args)
    _check_slug_args(args)

    # A GUI front-end's Cancel button sends SIGTERM to this process; make sure
    # that also stops whatever subprocess run() is currently waiting on
    # (umu-run/wine/winetricks), instead of just orphaning it.
    signal.signal(signal.SIGTERM, _handle_sigterm)
    if hasattr(signal, 'SIGBREAK'):           # Windows: Ctrl+Break to our group
        signal.signal(signal.SIGBREAK, _handle_sigterm)
    watch_gui_cancel()                        # Windows GUI: Stop sets an event
    for line in NX.migrate():
        print(f"  Moved {line} (old path kept as a symlink).", file=sys.stderr)
    # Under the GUI stdout is a pipe (block-buffered by default), which held
    # status lines like "[3/4] Running setup.exe" back for the whole install.
    # UTF-8 always: a Windows console's code page (cp1252/cp437) can't print
    # Doctor's ✓/✗ or many titles, and the GUI decodes our output as UTF-8.
    for stream, line_buffered in ((sys.stdout, True), (sys.stderr, False)):
        try:
            stream.reconfigure(encoding='utf-8', errors='replace',
                               **({'line_buffering': True} if line_buffered else {}))
        except (AttributeError, ValueError):
            pass

    # Which Steam account gets the shortcuts. CLI beats config; both beat
    # auto-detection. Must be set before any find_steam_userdata() call.
    set_steam_account_pin(args.steam_account or load_config().get('steam_account'))

    install_base = resolve_install_base(args.install_dir)

    for when, handler in COMMANDS:
        if when(args) if callable(when) else getattr(args, when):
            handler(args, install_base)
            sys.exit(0)
    if features.has('proton'):
        cmd_install(args, install_base)
    else:                       # Windows: setup.exe natively, as administrator
        cmd_install_win(args, install_base)


# Siblings, imported last: they import this module too, and every use
# below is inside a function, so the cycle resolves at call time.
from .agent import (cmd_agent, cmd_agent_enable, cmd_agent_status,
    cmd_check_alerts)  # noqa: E402
from .apply import (cmd_apply, cmd_from_protongen, cmd_keep_try, cmd_perf,
    cmd_protongen_default, cmd_set_launch, cmd_set_proton, cmd_show_launch)  # noqa: E402
from .config import load_config, resolve_install_base, resolve_scan_dirs  # noqa: E402
from .launchbase import (cmd_apply_base_all, cmd_base_edit, cmd_base_new_games, cmd_base_perf,
    cmd_base_profile, cmd_base_seen, cmd_follow_base, cmd_reset_to_base, cmd_set_base,
    cmd_this_pc, cmd_this_pc_set)  # noqa: E402
from .steambase import cmd_steam_base, cmd_steam_base_flush, cmd_steam_base_status  # noqa: E402
from .setupfacts import cmd_setup_facts  # noqa: E402
from .selfupdate import cmd_update_apply, cmd_update_prepare  # noqa: E402
from .doctor import (cmd_clean_orphan_compatdata, cmd_cleanup, cmd_cleanup_scan, cmd_doctor,
    cmd_list_steam_accounts, cmd_prune, cmd_quarantine_restore, find_orphan_compatdata)  # noqa: E402
from .downloads import (cmd_check_repack, cmd_repack_catalogue, cmd_repack_feed,
    cmd_repack_grab, cmd_repack_index, cmd_repack_page, cmd_repack_reject, cmd_torrent)  # noqa: E402
from .gamecmds import (add_existing_to_steam, cmd_achievements, cmd_add_heroic, cmd_add_steam,
    cmd_detect, cmd_discard_incomplete, cmd_prefix_tool, cmd_refetch_art, cmd_reindex,
    cmd_rename, cmd_repair_launchers, cmd_scan, cmd_set_exe, cmd_trash_repack)  # noqa: E402
from .friends import cmd_friends  # noqa: E402
from .heroic import remove_heroic_entry  # noqa: E402
from .info import (cmd_apply_recipe, cmd_explain_log, cmd_freebies, cmd_game_facts,
    cmd_game_tips, cmd_gamedb,
    cmd_history, cmd_insights, cmd_news, cmd_news_feed, cmd_news_source, cmd_store_info)  # noqa: E402
from .manage import cmd_library, cmd_list, cmd_running  # noqa: E402
from .protoncmds import (cmd_list_protons, cmd_proton_install, cmd_proton_migrate,
    cmd_proton_releases, cmd_proton_remove, cmd_protondb, cmd_protons)  # noqa: E402
from .registry import load_registry, registry_get  # noqa: E402
from .running import (cmd_bench_results, cmd_benchmark, cmd_open_url, cmd_pause,  # noqa: E402
    cmd_stop)
from .sgdb import (cmd_art_variants, cmd_fill_art, cmd_folder_cover, cmd_set_art, cmd_set_sgdb,
    cmd_sgdb_search, SGDB_KINDS)  # noqa: E402
from .steam import set_steam_account_pin  # noqa: E402
from .stores import (cmd_store_sign_in, cmd_store_sign_in_url,
    cmd_store_sign_out, cmd_store_status, cmd_store_sync, STORES)  # noqa: E402
from .storeinstall import (cmd_store_dlc, cmd_store_install, cmd_store_update,  # noqa: E402
    cmd_store_verify)
from .integrity import cmd_check_integrity  # noqa: E402
from .savedata import (_report_failed_copies, AUTO, backup_manifest_saves, backup_prefix_saves,
    backup_source, find_save_backup, is_manifest_backup, last_fingerprint, latest_save_backup,
    NO_SAVE_PATHS,
    PRE_RESTORE, prune_auto_backups, remember_fingerprint, restore_manifest_saves,
    restore_prefix_saves, save_backups, save_source, saves_fingerprint, source_files,
    steam_save_source)  # noqa: E402
from .sunshine import (cmd_launch, cmd_launch_via, cmd_sunshine, cmd_track_session,
    remove_steam_shortcut)  # noqa: E402
from .uninstall import cmd_make_room, cmd_uninstall  # noqa: E402
from .install import cmd_install  # noqa: E402
from .install_win import cmd_install_win  # noqa: E402
from .backup import cmd_export_settings, cmd_import_settings  # noqa: E402
from .importgame import cmd_add_exe, cmd_import  # noqa: E402
from .move import cmd_move, move_targets  # noqa: E402
from .snapshots import cmd_snapshots  # noqa: E402
from .report import (cmd_report_collect, cmd_report_dismiss, cmd_report_pending,
    cmd_report_preview, cmd_report_refresh, cmd_report_send, cmd_report_sent,
    cmd_report_sent_remove, cmd_report_similar, cmd_report_status, cmd_report_url)  # noqa: E402
from .stats import cmd_stats_ping, cmd_stats_preview, cmd_stats_sent  # noqa: E402
