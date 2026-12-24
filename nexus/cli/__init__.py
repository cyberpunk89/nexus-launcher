"""nexus-cli — the Nexus backend: installs FitGirl repacks via umu/Proton/Wine,
manages Steam/Heroic entries, Proton builds, cleanup and the game library.

The code lives in the modules of this package, one per area (common is the
base layer; main parses arguments). This module re-exports the names
bin/nexus-cli, the tools and the tests ask it for, as `nexus.cli.<name>`; a
module of the package imports from its siblings. To patch a name in tests, patch it where it is used: each module
imports what it needs (tests/patching.py does that for every module)."""

from nexus.inno import inno_header  # noqa: F401
from .common import (
    _ACTIVE_PROC, _BACKED_UP, _BACKUP_TS_RE, _cached_read, _load_toml, APPLICATIONS_DIR,
    ARTWORK_DIR, atomic_write, backup_file, BACKUP_KEEP, CLI_BIN, CONFIG_PATH, DATA_DIR,
    default_install_base, emit_event, existing_ancestor, log, LOG_DIR, Logger, make_slug, run,
    decoded, SAVES_DIR, SGDB_API, STEAM_ROOT, use_logger, valid_slug, win_path, wine_env)  # noqa: F401
from .repack import (
    _install_session, clean_repack_name, compute_md5, CONSOLE_HOST, detect_game_name,
    exe_candidates, existing_install_root, proton_ships, find_exe_in_dir, incomplete_installs,
    INCOMPLETE_MARKER, INNO_SILENT, InstallProgress, InstallReport, preflight_hard_disk_check,
    repack_fingerprint, setup_product_name, setup_redists, silent_setup_overrides, verify_bins,
    write_incomplete_marker)  # noqa: F401
from .runner import (
    _PROTON_SCAN, _proton_wine_is_native, _umu_env, BENCH_HOOK, browser_muted, NO_BROWSER,
    prepare_prefix, Prefix, run_installer, run_windows_tools, Tool, damaged_protons,
    find_proton, init_prefix, list_protons, proton_by_name, proton_repair_tag,
    PROTON_SEARCH_DIRS, proton_tool_name, resolve_game_proton, resolve_umu_gameid,
    select_runner, write_launch_script)  # noqa: F401
from .config import load_config, resolve_scan_dirs  # noqa: F401
from .registry import (
    load_registry, register_game, registry_get, registry_lock, REGISTRY_PATH, save_registry,
    touch_last_played, update_registry_entry, update_registry_size)  # noqa: F401
from .sgdb import (
    _cache_json, _cache_set, _download, _sgdb_get, cached_sgdb_id, _sgdb_json, _variant,
    art_dir_for, art_variants, cmd_fill_art, cmd_set_art, cmd_set_sgdb, fetch_artwork,
    folder_cover, overlay_art, read_sgdb_match, save_art, SGDB_CACHE, sgdb_game_id, sgdb_search)  # noqa: F401
from .launchprofile import (
    apply_perf, decode_protongen_code, empty_profile, format_launch_options, gamescope_argv,
    heroic_launch_fields, LaunchParseError, changed_keys, count_changes, diff_profile,
    merge_fields, merge_profile, LSFG_CONF, lsfg_installed, lsfg_set, lsfg_state,
    parse_launch_options, parse_perf_args, perf_state, profile_from_protongen_config,
    PROTONGEN_CODE_PREFIX, protongen_heroic_id, PROTONGEN_STATE, split_wrappers, try_profile,
    WRAPPER_RANK)  # noqa: F401
from .steam import (
    _copy_grid_art, _read_compat_mapping, _redirect_compatdata, _stored_appid,
    _wait_for_steam_closed, _write_compat_mapping, add_steam_shortcut_native,
    find_steam_userdata, load_shortcuts, resolve_steam_account, set_steam_compat_tool,
    steam_accounts, steam_is_running)  # noqa: F401
from .steam import (
    _vdf_unescape, launch_options_raw, LocalConfigError, set_launch_options_raw)  # noqa: F401
from . import integrity  # noqa: F401
from .savedata import (
    _is_save_noise, _unique_dir, backup_prefix_saves, find_prefix_savedata, latest_save_backup,
    PRE_RESTORE, restore_prefix_saves)  # noqa: F401
from .desktop import (
    _desktop_path, write_desktop_entry)  # noqa: F401
from .heroic import (
    _heroic_app_name, add_heroic_entry, find_heroic_config, remove_heroic_entry)  # noqa: F401
from .manage import (
    _cover_path, _game_by_id, cmd_library, cmd_list, cmd_running, managed_entries, owned_games)  # noqa: F401
from .running import (
    _OPEN_URL_RE, _proc_state, cmd_benchmark, cmd_open_url, cmd_pause, cmd_stop,
    parse_mangohud_csv, running_repacks, stop_targets)  # noqa: F401
from .sunshine import (
    _launch_through_steam, _run_session, _sunshine_find, cmd_launch, cmd_launch_via,
    cmd_sunshine, cmd_track_session, game_has_steam_shortcut, launch_log_path,
    prefix_processes, steam_shortcut_url, SUNSHINE_APPS, SUNSHINE_ART, sunshine_entry,
    sunshine_has)  # noqa: F401
from .uninstall import (
    _owned_game_dir, cmd_make_room, cmd_uninstall, make_room, saves_state)  # noqa: F401
from .apply import (
    _require_entry, cmd_apply, cmd_keep_try, cmd_perf, cmd_set_launch, profile_owns_options,
    regen_launch_sh, sync_heroic, sync_steam)  # noqa: F401
from .launchbase import (
    apply_base_all, base_for_install, cmd_base_edit, ensure_base, ensure_launchers_current,
    follow, following, game_state, load_base, mark_applied, materialize, offer_base_on_install,
    reset_to_base, save_base)  # noqa: F401
from .steambase import (
    ensure_hook, find_tokens, hook_dir, insert_token, remove_token, render_sh, set_follow,
    TokenError, write_app_file)  # noqa: F401
from .protoncmds import ge_update  # noqa: F401
from .downloads import (
    _torrent_mark, cmd_check_repack, cmd_repack_grab, cmd_repack_page, cmd_torrent, send_alerts)  # noqa: F401
from .info import (
    _llm_config, cmd_game_tips, cmd_gamedb, cmd_history, CONFIG_SECRETS, config_secrets_doctor)  # noqa: F401
from .gamecmds import (
    _local_artwork, cmd_add_steam, cmd_detect, cmd_repair_launchers, scan_repacks)  # noqa: F401
from .doctor import (
    _looks_unmounted, _steam_libraries, cmd_doctor, cmd_prune, doctor_checks,
    find_orphan_compatdata, quarantined)  # noqa: F401
from .setupfacts import setup_facts  # noqa: F401
from .entry import _cmd_restore_saves, _main, build_parser, COMMANDS, main  # noqa: F401
from .install import cmd_install  # noqa: F401
from .agent import (
    _take_lock, Agent, AGENT_LOCK, agent_status, cmd_agent_enable, cmd_agent_status,
    cmd_check_alerts, install_cmd, playing, UNIT_DIR, UNIT_NAME, unit_text)  # noqa: F401
from .move import cmd_move, move_targets, rebase  # noqa: F401
from .snapshots import (
    auto_snapshot, convert, fs_type, is_subvolume, list_snapshots, make_game_dir,
    remove_game_dir, rollback, SnapshotError, take)  # noqa: F401
from .importgame import cmd_add_exe, cmd_import, guess_name  # noqa: F401
from .backup import (
    BackupError, export_settings, import_settings, keep_secrets, strip_secrets)  # noqa: F401
from .friends import (
    cmd_friends, FriendsError)  # noqa: F401
from . import storeinstall  # noqa: F401
from . import report  # noqa: F401
