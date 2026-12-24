"""config.toml, read one way by everything: the CLI, the window and the
shared modules. `read` gives the tables, `table` one of them, `flat` the
settings the CLI and the window share as one dict, `load` that dict with
the environment's keys on top.

A hand-edited file never crashes a reader: a section or value of the wrong
type counts as not set, and "false", "no" or 0 mean the same as false. A few
opt-in switches take only a real `true` (`is True` where they are read), so
that an update never turns one on for a file that had it off."""

import os
import tomllib
from pathlib import Path

from . import paths

# The credentials config.toml can hold: (section, key, what it is).
CONFIG_SECRETS = (('steamgriddb', 'api_key', 'SteamGridDB key'),
                  ('gamedb', 'token', 'Game-db token'),
                  ('torrent', 'password', 'torrent client password'),
                  ('notify', 'ntfy_token', 'ntfy token'),
                  ('steam', 'web_api_key', 'Steam Web API key'),
                  ('itad', 'key', 'IsThereAnyDeal key'))
# Nexus's own credentials in the environment: no installer or game needs to
# see them, and no report shows them.
SECRET_ENV = ('GITHUB_TOKEN', 'NEXUS_GAMEDB_TOKEN', 'STEAMGRIDDB_API_KEY', 'STEAM_WEB_API_KEY',
              'ITAD_API_KEY')


def as_bool(v, default: bool = True) -> bool:
    """`steam = "no"` is a truthy string; only real booleans, and the words
    1/true/yes/on (any case), count as on; 0/false/no/off as off."""
    if isinstance(v, bool):
        return v
    if isinstance(v, int):
        return v != 0
    if isinstance(v, str):
        return v.strip().lower() in ('1', 'true', 'yes', 'on')
    return default


def _text(v) -> str | None:
    """A name or path; None when unset or not one."""
    return str(v) if v and isinstance(v, (str, int)) and not isinstance(v, bool) else None


def _word(v) -> str | None:
    return str(v or '').strip() or None


def _int(v, low: int, high: int, default: int) -> int:
    try:
        return max(low, min(high, int(v)))
    except (TypeError, ValueError, OverflowError):
        return default


def read(path: Path | None = None) -> dict:
    """The parsed file. Raises OSError, or ValueError when it isn't valid TOML."""
    path = path or paths.CONFIG_PATH
    return tomllib.loads(path.read_text(encoding='utf-8-sig'))      # Notepad's BOM


def section(data: dict, name: str) -> dict:
    """data[name], {} when it's missing or not a table."""
    s = data.get(name)
    return s if isinstance(s, dict) else {}


def table(name: str, path: Path | None = None) -> dict:
    """One section of the file; {} when there is none or it can't be read."""
    try:
        return section(read(path), name)
    except (OSError, ValueError):
        return {}


def repacks_on(data: dict) -> bool:
    """Settings › Repack features."""
    return as_bool(section(data, 'repacks').get('enabled', True))


def sale_min_cut(data: dict) -> int:
    """[alerts] sale_min_cut, 0 to 100; 0 is off."""
    return _int(section(data, 'alerts').get('sale_min_cut', 0), 0, 100, 0)


def flat(data: dict) -> dict:
    """The shared settings. None means not set, for those without a default."""
    def get(name, key, default=None):
        return section(data, name).get(key, default)

    dirs = get('install', 'scan_dirs') or []
    discord = str(get('discord', 'client_id') or '').strip()
    url = str(get('report', 'url') or '').strip()
    count = get('stats', 'count')
    cfg = {
        'api_key': _text(get('steamgriddb', 'api_key')),
        'steam': as_bool(get('integrations', 'steam')),
        'steam_account': _text(get('integrations', 'steam_account')),
        'desktop': as_bool(get('integrations', 'desktop')),
        'heroic': as_bool(get('integrations', 'heroic')),
        'keep_awake': as_bool(get('integrations', 'keep_awake')),
        'install_base': _text(get('install', 'base')),
        'scan_dir': _text(get('install', 'scan_dir')),
        'scan_dirs': [str(d) for d in dirs] if isinstance(dirs, list) else [str(dirs)],
        # Silent installs (no setup window) unless turned off.
        'unattended': as_bool(get('install', 'unattended')),
        'trash_repack': as_bool(get('install', 'trash_repack'), default=False),
        # Unpack GOG installers with innoextract: only exactly "extract".
        'install_unpack': 'extract' if get('install', 'unpack') == 'extract' else 'run',
        # On btrfs each game gets its own subvolume, so it can be snapshotted.
        'subvolumes': as_bool(get('install', 'subvolumes')),
        'snapshots_keep': _int(get('snapshots', 'keep', 1), 1, 20, 1),
        'runner': str(get('runner', 'backend') or 'auto').lower(),
        # The Proton games are *played* with (launch.sh, Steam, Heroic). The
        # older [heroic] proton key means the same thing and is still honoured.
        'proton': _text(get('runner', 'proton')),
        'heroic_proton': _text(get('heroic', 'proton')),
        # Discord Rich Presence needs the id of an application you created at
        # discord.com/developers; none set = no presence.
        'discord_client_id': discord if discord.isdigit() else None,
        'repacks': repacks_on(data),
        # [report] relay = false hides "Send anonymously"; url points it at
        # another relay (testing, or a fork's own).
        'report_relay': as_bool(get('report', 'relay')),
        'report_url': url if url.startswith('https://') else None,
        # The anonymous install count (nexus/stats.py): None until the user
        # answers with a real true or false, so nothing else ever sends it.
        'stats_count': count if isinstance(count, bool) else None,
        # Steam friends (nexus/cli/friends.py): the user's own Web API key.
        'steam_web_api_key': _word(get('steam', 'web_api_key')),
        'friends_enabled': get('friends', 'enabled') is True,
        'friends_steamid': _word(get('friends', 'steamid')),
        # Deals without Game-db (nexus/localdeals.py): an optional IsThereAnyDeal key.
        'itad_key': _word(get('itad', 'key')),
        'deals_country': _word(get('deals', 'country')),
        # Also read Steam's own game log (nexus/steamlog.py); nexus/ledger.py (w-151).
        'import_steam_log': as_bool(get('history', 'import_steam_log')),
        'ledger': as_bool(get('history', 'ledger')),
        # a save backup after each session whose saves changed (w-247)
        'auto_save_backup': as_bool(get('saves', 'auto_backup')),
        # a GOG game with a Linux build installs that one (w-209)
        'prefer_native': as_bool(get('gog', 'prefer_native')),
    }
    # Send play time back to the store after a session (w-261): opt-in.
    for store in ('epic', 'gog'):
        cfg[f'send_playtime_{store}'] = as_bool(get(store, 'send_playtime'), default=False)
    # Override Epic's launcher client constants (sources/epic.py) if Epic
    # rotates them; unset: None (w-228).
    for k in ('client_id', 'client_secret', 'user_agent', 'label'):
        cfg[f'epic_{k}'] = _word(get('epic', k))
    return cfg


def with_env(cfg: dict) -> dict:
    """cfg, with the keys set in the environment instead of the file's."""
    for key, var in (('api_key', 'STEAMGRIDDB_API_KEY'), ('itad_key', 'ITAD_API_KEY'),
                     ('steam_web_api_key', 'STEAM_WEB_API_KEY')):
        cfg[key] = os.environ.get(var, '').strip() or cfg[key]
    return cfg


def load(path: Path | None = None) -> dict:
    """`flat` with the environment's keys; defaults when the file is missing
    or broken (the CLI's load_config is the one that says so)."""
    try:
        data = read(path)
    except (OSError, ValueError):
        data = {}
    return with_env(flat(data))
