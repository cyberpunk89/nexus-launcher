"""Extra stores the library reads besides Steam and Heroic (steamlib keeps
those). Each source is a module with a `Source`: it says whether its store is
on this machine, lists the installed games as the same dicts steamlib.scan
emits, and reports its own health for the Health page. A source with an
account (GOG) also lists the games owned but not installed (`owned()`, from
its own cache, never the network) and launches its games (`launch(game)`).
A source that fails is logged and reported, never allowed to break the
library."""

import logging
from typing import Protocol

log = logging.getLogger(__name__)

# Stores whose games Nexus installs and updates from the store's own servers:
# store name -> the module with resolve/fetcher/latest (see cli/storeinstall.py).
# Here, not in the CLI, so the update check can use it without importing nexus.cli.
CONTENT_ADAPTERS = {'gog': 'nexus.sources.gog_content'}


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
