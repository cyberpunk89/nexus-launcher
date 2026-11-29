"""Covers for the Install page's rows and cards (w-173), best first:

1. a tracked download's Steam appid -> the library cover through ArtCache;
2. only when a SteamGridDB key is set: the folder's name looked up on
   SteamGridDB (`--folder-cover`, a CLI job: the GUI never waits on it);
3. nothing -> the caller keeps its placeholder.

Nothing here owns a widget. The page asks `get()` for a local image path
while it paints, and `ready` fires when one more cover has arrived, so a
card deleted meanwhile is simply not asked again."""

import re

from PyQt6.QtCore import pyqtSignal, QObject

from .art import ART
from .common import alive

STEAM_COVER = ("https://shared.akamai.steamstatic.com/store_item_assets/steam/apps/"
               "{appid}/library_600x900.jpg")

_BRACKETS = re.compile(r'\s*[\[(].*?[\])]')
_TAIL = re.compile(r'(?:\s+[-–+,]\s|\s+(?:v\d|build\b|update\b|dlcs?\b|multi\d)).*$', re.I)


def search_name(folder: str) -> str:
    """The game's title from a repack folder's name: "Game Name [Repack] v1.2"
    -> "Game Name". Empty when nothing is left."""
    name = _BRACKETS.sub('', folder or '').replace('_', ' ').strip()
    if ' ' not in name:                    # Game.Name.v1.2 -> Game Name v1 2
        name = name.replace('.', ' ')
    return _TAIL.sub('', name).strip() or name


def steam_cover_url(appid) -> str | None:
    return STEAM_COVER.format(appid=int(appid)) if str(appid or '').isdigit() else None


class CoverSource(QObject):
    ready = pyqtSignal()        # a cover arrived (or was decoded): paint again

    def __init__(self, parent=None):
        super().__init__(parent)
        self.sgdb = False               # a SteamGridDB key is set
        self.found: dict[str, str] = {}      # key -> local image path
        self._steam: set[str] = set()        # keys whose Steam cover was asked for
        self._steam_failed: set[str] = set()
        self._asked: set[str] = set()        # keys with a name lookup started

    @staticmethod
    def key(name: str, appid) -> str:
        return f"steam:{int(appid)}" if str(appid or '').isdigit() \
            else f"name:{search_name(name).lower()}"

    def get(self, name: str, appid) -> str | None:
        """The cover's image file if it's there now, else None; the first
        call for a game starts getting it (and `ready` fires when it's in)."""
        key = self.key(name, appid)
        if key in self.found:
            return self.found[key]
        url = steam_cover_url(appid)
        if url and key not in self._steam:
            self._steam.add(key)
            path = ART.cached(url)
            if path:
                self.found[key] = path
                return path
            ART.fetch(url, lambda p, k=key, c=self: c._arrived(k, p),
                      lambda k=key, c=self: c._steam_missed(k))
            return None
        if (not url or key in self._steam_failed) and self.sgdb:
            self._lookup(key, name)
        return None

    def decoded(self, _pm=None):
        """An image decode finished (ART.request's callback)."""
        if alive(self):
            self.ready.emit()

    # ---- the steps ----
    def _arrived(self, key: str, path: str):
        if alive(self):
            self.found[key] = path
            self.ready.emit()

    def _steam_missed(self, key: str):
        if alive(self):
            self._steam_failed.add(key)
            self.ready.emit()           # paint again: the name lookup is next

    def _lookup(self, key: str, name: str):
        title = search_name(name)
        if key in self._asked or not any(ch.isalnum() for ch in title):
            return
        self._asked.add(key)
        cli_json(['--folder-cover', title, '--json'],
                 lambda data, _err, k=key, c=self: c._answered(k, data))

    def _answered(self, key: str, data):
        if not alive(self):
            return
        url = (data or {}).get('url') if isinstance(data, dict) else None
        if not isinstance(url, str) or not url.startswith('https://'):
            return
        path = ART.cached(url)
        if path:
            self._arrived(key, path)
        else:
            ART.fetch(url, lambda p, k=key, c=self: c._arrived(k, p))


from .jobs import cli_json  # noqa: E402
