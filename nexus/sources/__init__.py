"""Extra stores the library reads besides Steam and Heroic (steamlib keeps
those). Each source is a module with a `Source`: it says whether its store is
on this machine, lists the installed games as the same dicts steamlib.scan
emits, and reports its own health for the Health page. A source with an
account (GOG) also lists the games owned but not installed (`owned()`, from
its own cache, never the network) and launches its games (`launch(game)`).
A source that fails is logged and reported, never allowed to break the
library."""

import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

log = logging.getLogger(__name__)

# Stores whose games Nexus installs and updates from the store's own servers:
# store name -> the module with resolve/fetcher/latest (see cli/storeinstall.py).
# Here, not in the CLI, so the update check can use it without importing nexus.cli.
CONTENT_ADAPTERS = {'gog': 'nexus.sources.gog_content', 'epic': 'nexus.sources.epic_content'}

# Stores whose installed games need the store's sign-in on their command line
# at every start: store name -> the module with launch_args(entry, get=, auth=,
# say=) and launch_done(entry). The session tracker asks it just before the
# game starts; Steam shortcuts and app-menu entries of these games go through
# `nexus-cli --launch` so they get it too.
STORE_AUTH = {'epic': 'nexus.sources.epic'}

# Stores whose games another launcher installed can be adopted (cli/adopt.py):
# store name -> the module with `adoptable() -> [Found] | None`.
ADOPTERS = {'epic': 'nexus.sources.epic'}


def store_auth(entry: dict | None):
    """The STORE_AUTH module for a registry entry, or None."""
    import importlib
    name = STORE_AUTH.get(str((entry or {}).get('store') or ''))
    return importlib.import_module(name) if name else None


def needs_store_auth(entry: dict | None) -> bool:
    return str((entry or {}).get('store') or '') in STORE_AUTH


LAUNCHER_NAMES = {'heroic': 'Heroic', 'egl': 'Epic Games Launcher'}


def launcher_name(by) -> str:
    """The name of the launcher that keeps an adopted game (Found.by)."""
    return LAUNCHER_NAMES.get(str(by), str(by).capitalize())


def adopted_text(store: str, n: int, by) -> str:
    """The one line that says games were adopted (CLI and window)."""
    who = launcher_name(by)
    return (f"Adopted {n} {store.capitalize()} game{'s' if n != 1 else ''} from {who}; "
            f"{who} keeps {'their' if n != 1 else 'its'} files and updates")


@dataclass(frozen=True)
class Found:
    """A game another launcher installed that Nexus can register where it is
    (cli/adopt.py): `app` the store's id, `exe` and `install_dir` as the
    other launcher has them, `prefix` the Wine prefix it runs in (None: it
    has none yet), `proton` the Proton build's name if it runs with one,
    `by` which launcher (Heroic, later the Epic launcher), `extra` the
    store's own registry keys (Epic's `epic: {...}`)."""
    app: str
    title: str
    exe: Path
    install_dir: Path
    prefix: 'Path | None' = None
    proton: 'str | None' = None
    build: str = ''
    args: tuple = ()
    by: str = ''
    extra: dict = field(default_factory=dict)


@dataclass(frozen=True)
class DlcContent:
    """One DLC ready to install into its game's folder (w-249), as a store's
    adapter hands it to cli/storeinstall.py: its own file lists (`game`, and
    `support` for the install script), `fetch(chunk) -> bytes` for them, and
    `ref` (with `extra`) what the store needs to fetch it again later (a store
    app name for Epic; GOG's is the DLC's own id). Nothing signed is kept here."""
    id: str
    name: str
    game: object
    support: object
    fetch: object = field(default=None, repr=False)
    ref: str = ''
    version: str = ''
    extra: dict = field(default_factory=dict)       # what the store also needs for `ref` (Epic's namespace)


class Source(Protocol):
    name: str

    def available(self) -> bool: ...

    def installed(self) -> list[dict]: ...

    def health(self) -> dict: ...


def _all() -> list[Source]:
    from . import epic, gog
    return [epic.Epic(), gog.Gog()]


def sources(candidates: list[Source] | None = None) -> list[Source]:
    """The sources whose store is on this machine."""
    out = []
    for s in _all() if candidates is None else candidates:
        try:
            if s.available():
                out.append(s)
        except Exception:
            log.exception("source %s: availability check failed", s.name)
    return out


def installed_games(candidates: list[Source] | None = None) -> list[dict]:
    """Every available source's installed games, in source order."""
    games = []
    for s in sources(candidates):
        try:
            games += s.installed()
        except Exception:
            log.exception("source %s: reading installed games failed", s.name)
    return games


def owned_games(candidates: list[Source] | None = None) -> list[dict]:
    """Every available source's owned-not-installed games (sources with an
    `owned()` only); a source that throws is logged and skipped."""
    games = []
    for s in sources(candidates):
        if not hasattr(s, 'owned'):
            continue
        try:
            games += s.owned()
        except Exception:
            log.exception("source %s: reading owned games failed", s.name)
    return games


def find(slug: str, candidates: list[Source] | None = None) -> 'tuple[Source, dict] | None':
    """(source, installed game) for a source game's slug, or None."""
    for s in sources(candidates):
        try:
            for g in s.installed():
                if g.get('slug') == slug:
                    return s, g
        except Exception:
            log.exception("source %s: reading installed games failed", s.name)
    return None
