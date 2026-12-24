"""config.toml: reading it, and where games get installed."""

import sys
from pathlib import Path

from nexus import configfile

from .common import CONFIG_PATH, default_install_base, default_scan_dir


def load_config() -> dict:
    """The settings of ~/.config/nexus/config.toml as a flat dict (see
    configfile.flat). Missing file or parse error: the defaults."""
    try:
        data = configfile.read(CONFIG_PATH)
    except OSError:
        data = {}
    except ValueError as e:
        print(f"  [!] {CONFIG_PATH} is not valid TOML ({e}) — using defaults.",
              file=sys.stderr)
        data = {}
    # steam_mode is gone -- Steam shortcuts always point at the game .exe now.
    # Warn once so an old config doesn't look like it still does something.
    if str(configfile.section(data, 'integrations').get('steam_mode')).lower() == 'launcher':
        print("  [i] config [integrations] steam_mode is no longer used — Steam "
              "shortcuts always point at the game .exe now.", file=sys.stderr)
    return configfile.with_env(configfile.flat(data))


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
