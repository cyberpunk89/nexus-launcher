"""Reading and writing config.toml from the GUI."""

import json
import re

from nexus import configfile, gamedb, net, platform
from nexus.configfile import as_bool, section

from .common import CONFIG_PATH


class ConfigError(Exception):
    pass


def _read_config_toml() -> dict:
    """Parsed config.toml ({} if missing). Raises ConfigError if it exists
    but isn't valid TOML — callers must then not write over it."""
    try:
        return configfile.read(CONFIG_PATH)
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as e:
        raise ConfigError(f"{CONFIG_PATH}: {e}") from None


def load_config() -> dict:
    """Flat view of config.toml: what the CLI reads too (configfile.flat, so
    both agree) and the window's own settings. Values are None when unset, so
    the Settings dialog can tell "not configured" from "configured to the
    default"; 'error' says why the file couldn't be read."""
    error = None
    try:
        data = _read_config_toml()
    except ConfigError as e:
        data, error = {}, str(e)
    cfg = {k: v for k, v in configfile.flat(data).items() if not k.startswith('epic_')}
    cfg['error'] = error
    cfg['news'] = as_bool(section(data, 'news').get('enabled'))
    gd = section(data, 'gamedb')
    cfg['gamedb_url'] = gd.get('url') or None
    cfg['gamedb_token'] = gd.get('token') or None
    cfg['gamedb_cfg_enabled'] = as_bool(gd.get('enabled'), default=False)
    cfg['gamedb_games'] = as_bool(gd.get('games'))
    cfg['gamedb_device'] = gd.get('device') or None
    cfg['gamedb_upload_sessions'] = gd.get('upload_sessions') is True
    cfg['gamedb_upload_other'] = gd.get('upload_other') is True
    cfg['gamedb_upload_library'] = as_bool(gd.get('upload_library'))
    cfg['gamedb_enabled'] = gamedb.settings()['enabled']       # config, or the env token
    tr = section(data, 'torrent')
    client = str(tr.get('client') or '').lower()
    cfg['torrent_client'] = client if client in ('transmission', 'qbittorrent') else None
    for k in ('url', 'username', 'password', 'download_dir'):
        cfg[f'torrent_{k}'] = str(tr[k]) if tr.get(k) else None
    try:
        cfg['torrent_seed_ratio'] = float(tr['seed_ratio']) if 'seed_ratio' in tr else None
    except (TypeError, ValueError):
        cfg['torrent_seed_ratio'] = None
    dl = section(data, 'downloads')
    cfg['queue_reorder'] = dl.get('queue_reorder') is not False    # config only, no Settings row
    cfg['slow_while_playing'] = dl.get('slow_while_playing') is True    # opt-in (nexus/slowplay.py)
    al = section(data, 'alerts')
    for k in ('atl', 'fitgirl', 'repack_updates', 'proton'):
        cfg[f'alerts_{k}'] = as_bool(al.get(k))
    cfg['alerts_free'] = al.get('free') is True         # opt-in, unlike the others
    cfg['alerts_sale_min_cut'] = configfile.sale_min_cut(data)
    return cfg


def _toml_literal(v) -> str:
    if isinstance(v, bool):
        return 'true' if v else 'false'
    if isinstance(v, int):
        return str(v)
    if isinstance(v, (list, tuple)):
        return '[' + ', '.join(json.dumps(str(x), ensure_ascii=False) for x in v) + ']'
    return json.dumps(str(v), ensure_ascii=False)   # a valid TOML basic string


def toml_update(text: str, updates: dict) -> str:
    """Set (or, with None, remove) simple `key = value` lines in [section]s,
    leaving comments, unknown keys, ordering and inline comments alone.
    `updates` maps (section, key) -> value."""
    lines = text.splitlines()
    header = re.compile(r'^\s*\[([^\[\]]+)\]\s*(#.*)?$')
    for (section, key), value in updates.items():
        start = next((i for i, l in enumerate(lines)
                      if (m := header.match(l)) and m.group(1).strip() == section), None)
        if start is None:
            if value is not None:
                if lines and lines[-1].strip():
                    lines.append('')
                lines += [f'[{section}]', f'{key} = {_toml_literal(value)}']
            continue
        end = next((i for i in range(start + 1, len(lines)) if header.match(lines[i])),
                   len(lines))
        kre = re.compile(rf'^(\s*{re.escape(key)}\s*=\s*)(\[[^\]]*\]|"(?:[^"\\]|\\.)*"|[^#\s]+)'
                         rf'(\s*#.*)?$')
        hit = next((i for i in range(start + 1, end) if kre.match(lines[i])), None)
        if hit is not None:
            if value is None:
                del lines[hit]
            else:
                m = kre.match(lines[hit])
                lines[hit] = f"{m.group(1)}{_toml_literal(value)}{m.group(3) or ''}"
        elif value is not None:
            at = end
            while at > start + 1 and not lines[at - 1].strip():
                at -= 1
            lines.insert(at, f'{key} = {_toml_literal(value)}')
    return '\n'.join(lines) + '\n'


def save_config(updates: dict) -> None:
    """Apply `updates` ((section, key) -> value|None) to config.toml in place.
    Raises ConfigError instead of overwriting a file that doesn't parse."""
    import tomllib
    _read_config_toml()                          # raises if currently invalid
    try:
        text = CONFIG_PATH.read_text(encoding='utf-8-sig')
    except FileNotFoundError:
        text = ''
    new = toml_update(text, updates)
    try:
        tomllib.loads(new)
    except ValueError as e:
        raise ConfigError(f"refusing to write invalid TOML: {e}") from None
    # 0600 from the first byte: it holds the SteamGridDB key and Game-db token
    net.write_atomic(CONFIG_PATH, new, mode=0o600)


def steam_running() -> bool:
    """Same test as the CLI's: the client or its web helper — from the
    process names alone (two pgrep runs cost ~15 ms; this is a few)."""
    return any(p.name in ('steam', 'steamwebhelper') for p in platform.processes())
