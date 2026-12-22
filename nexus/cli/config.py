"""config.toml: reading it, and where games get installed."""

import os
import sys
from pathlib import Path

from nexus.cfgvalue import as_bool

from .common import CONFIG_PATH, default_install_base, default_scan_dir


def load_config() -> dict:
    """Load ~/.config/nexus/config.toml. Returns a flat dict with
    keys: api_key, steam, steam_account, desktop, install_base, runner.
    Missing file / parse error -> defaults."""
    cfg = {'api_key': None, 'steam': True, 'steam_account': None,
           'desktop': True, 'heroic': True, 'proton': None,
           'heroic_proton': None, 'install_base': None, 'scan_dir': None, 'scan_dirs': [],
           'unattended': True, 'trash_repack': False, 'install_unpack': 'run', 'runner': 'auto',
           'discord_client_id': None, 'keep_awake': True, 'subvolumes': True,
           'snapshots_keep': 1, 'repacks': True,
           'report_relay': True, 'report_url': None, 'steam_web_api_key': None,
           'friends_enabled': False, 'friends_steamid': None, 'stats_count': None,
           'itad_key': None, 'deals_country': None,
           'import_steam_log': True, 'ledger': True, 'prefer_native': True,
           'epic_client_id': None, 'epic_client_secret': None, 'epic_user_agent': None,
           'epic_label': None, 'auto_save_backup': True,
           'send_playtime_epic': False, 'send_playtime_gog': False}

    try:
        import tomllib
    except ImportError:
        print("  [!] Python < 3.11 (no tomllib) — config.toml ignored.", file=sys.stderr)
        tomllib = None
    try:
        if tomllib is None:
            raise OSError
        data = tomllib.loads(CONFIG_PATH.read_text(encoding='utf-8-sig'))  # Notepad's BOM
        cfg['api_key'] = data.get('steamgriddb', {}).get('api_key') or None
        integ = data.get('integrations', {})
        cfg['steam'] = as_bool(integ.get('steam', True))
        # steam_mode is gone -- Steam shortcuts always point at the game .exe
        # now. Warn once so an old config doesn't look like it still does
        # something.
        if (integ.get('steam_mode') or '').lower() == 'launcher':
            print("  [i] config [integrations] steam_mode is no longer used — Steam "
                  "shortcuts always point at the game .exe now.", file=sys.stderr)
        cfg['steam_account'] = (integ.get('steam_account') or None)
        cfg['desktop'] = as_bool(integ.get('desktop', True))
        cfg['heroic'] = as_bool(integ.get('heroic', True))
        cfg['heroic_proton'] = data.get('heroic', {}).get('proton') or None
        cfg['install_base'] = data.get('install', {}).get('base') or None
        cfg['scan_dir'] = data.get('install', {}).get('scan_dir') or None
        dirs = data.get('install', {}).get('scan_dirs') or []
        cfg['scan_dirs'] = [str(d) for d in dirs] if isinstance(dirs, list) else [str(dirs)]
        # Silent installs (no setup window) unless turned off.
        cfg['unattended'] = as_bool(data.get('install', {}).get('unattended', True))
        cfg['trash_repack'] = as_bool(data.get('install', {}).get('trash_repack', False),
                                      default=False)
        # Unpack GOG installers with innoextract: only exactly "extract".
        cfg['install_unpack'] = ('extract' if data.get('install', {}).get('unpack') == 'extract'
                                 else 'run')
        cfg['runner'] = (data.get('runner', {}).get('backend') or 'auto').lower()
        # The Proton games are *played* with (launch.sh, Steam, Heroic). The
        # older [heroic] proton key means the same thing and is still honoured.
        cfg['proton'] = data.get('runner', {}).get('proton') or None
        # Discord Rich Presence needs the id of an application you created at
        # discord.com/developers; none set = no presence.
        cid = str(data.get('discord', {}).get('client_id') or '').strip()
        cfg['discord_client_id'] = cid if cid.isdigit() else None
        cfg['keep_awake'] = as_bool(integ.get('keep_awake', True))
        # On btrfs each game gets its own subvolume, so it can be snapshotted.
        cfg['subvolumes'] = as_bool(data.get('install', {}).get('subvolumes', True))
        # [report] relay = false hides "Send anonymously"; url points it at
        # another relay (testing, or a fork's own).
        rep = data.get('report') if isinstance(data.get('report'), dict) else {}
        cfg['report_relay'] = as_bool(rep.get('relay', True))
        url = str(rep.get('url') or '').strip()
        cfg['report_url'] = url if url.startswith('https://') else None
        # The anonymous install count (nexus/stats.py): None until the user
        # answers, so a missing key never sends anything.
        sc = data.get('stats') if isinstance(data.get('stats'), dict) else {}
        cfg['stats_count'] = sc.get('count') if isinstance(sc.get('count'), bool) else None
        # Steam friends (nexus/cli/friends.py): the user's own Web API key.
        st = data.get('steam') if isinstance(data.get('steam'), dict) else {}
        cfg['steam_web_api_key'] = str(st.get('web_api_key') or '').strip() or None
        # Deals without Game-db (nexus/localdeals.py): an optional IsThereAnyDeal key.
        it = data.get('itad') if isinstance(data.get('itad'), dict) else {}
        cfg['itad_key'] = str(it.get('key') or '').strip() or None
        dl = data.get('deals') if isinstance(data.get('deals'), dict) else {}
        cfg['deals_country'] = str(dl.get('country') or '').strip() or None
        fr = data.get('friends') if isinstance(data.get('friends'), dict) else {}
        cfg['friends_enabled'] = fr.get('enabled', False) is True
        cfg['friends_steamid'] = str(fr.get('steamid') or '').strip() or None
        # [history] import_steam_log: also read Steam's own game log (nexus/steamlog.py).
        hi = data.get('history') if isinstance(data.get('history'), dict) else {}
        cfg['import_steam_log'] = as_bool(hi.get('import_steam_log', True))
        cfg['ledger'] = as_bool(hi.get('ledger', True))     # nexus/ledger.py (w-151)
        sv = data.get('saves') if isinstance(data.get('saves'), dict) else {}
        # a save backup after each session whose saves changed (w-247)
        cfg['auto_save_backup'] = as_bool(sv.get('auto_backup', True))
        # Send play time back to the store after a session (w-261): opt-in.
        for store in ('epic', 'gog'):
            sec = data.get(store) if isinstance(data.get(store), dict) else {}
            cfg[f'send_playtime_{store}'] = as_bool(sec.get('send_playtime', False),
                                                    default=False)
        # [gog] prefer_native: a GOG game with a Linux build installs that one (w-209).
        gg = data.get('gog') if isinstance(data.get('gog'), dict) else {}
        cfg['prefer_native'] = as_bool(gg.get('prefer_native', True))
        # [epic] client_id / client_secret / user_agent / label: override Epic's launcher
        # client constants (sources/epic.py) if Epic rotates them; unset: None (w-228).
        ep = data.get('epic') if isinstance(data.get('epic'), dict) else {}
        for k in ('client_id', 'client_secret', 'user_agent', 'label'):
            cfg[f'epic_{k}'] = str(ep.get(k) or '').strip() or None
        rp = data.get('repacks')
        cfg['repacks'] = not isinstance(rp, dict) or rp.get('enabled', True) is not False
        try:
            cfg['snapshots_keep'] = max(1, min(20, int(
                data.get('snapshots', {}).get('keep', 1))))
        except (TypeError, ValueError):
            pass
    except OSError:
        pass
    except ValueError as e:
        print(f"  [!] {CONFIG_PATH} is not valid TOML ({e}) — using defaults.",
              file=sys.stderr)
    # Environment override for the API key
    cfg['api_key'] = os.environ.get('STEAMGRIDDB_API_KEY') or cfg['api_key']
    cfg['steam_web_api_key'] = (os.environ.get('STEAM_WEB_API_KEY') or '').strip() \
        or cfg['steam_web_api_key']
    cfg['itad_key'] = (os.environ.get('ITAD_API_KEY') or '').strip() or cfg['itad_key']
    return cfg


def resolve_install_base(cli_value: str | None) -> Path:
    """Resolve the install base with precedence: --install-dir > config
    [install] base > default. `cli_value` is None when the flag is absent."""
    if cli_value:
        return Path(cli_value).expanduser()
    configured = load_config().get('install_base')
    if configured:
        return Path(configured).expanduser()
    return default_install_base()


def resolve_scan_dirs(cli_value: str | None) -> list[Path]:
    """Folders --scan looks in: --scan-dir > config [install] scan_dir plus
    scan_dirs (a list, for repacks kept in more than one place) >
    ~/Downloads."""
    if cli_value:
        return [Path(cli_value).expanduser()]
    cfg = load_config()
    out: list[Path] = []
    for d in [cfg.get('scan_dir'), *(cfg.get('scan_dirs') or [])]:
        if d and Path(d).expanduser() not in out:
            out.append(Path(d).expanduser())
    return out or [default_scan_dir()]
