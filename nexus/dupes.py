"""One row per game: the rule that picks which copy of a game the library
shows when several sources have it (a repack and a Steam copy, GOG's
registry and a Nexus store install...). Pure, no Qt: the window
(gui.dashboard re-exports it) and `nexus-cli --library` use the same one."""

import re

from nexus.social import steam_appid

# Which source's copy is kept, best first (Nexus installs a GOG or Epic game itself).
DUP_ORDER = ('nexus', 'steam', 'gog', 'epic', 'heroic')

SEARCH_JUNK = re.compile(r"[™®©:'’\-_.,!?]+")


def norm(text: str) -> str:
    """A name as search and duplicate matching compare it: lower case,
    no ™/punctuation, single spaces."""
    return ' '.join(SEARCH_JUNK.sub(' ', (text or '').lower()).split())


def is_installed(g: dict) -> bool:
    return g.get('installed', True) is not False


def mark_duplicates(games: list[dict], enabled: bool = True) -> None:
    """The same game from more than one source (a repack and a Steam copy,
    an Epic and a Steam one…) keeps one tile: installed beats owned, then
    Nexus > Steam > GOG > Epic > Heroic (Nexus installs a GOG or Epic game itself),
    then more play time. The others get
    `dup_of` (the kept slug); the kept one lists the others' sources in
    `dup_also`. Matched by Steam store id (a source's `store_appid` counts),
    else by name."""
    for g in games:
        g.pop('dup_of', None)
        g.pop('dup_also', None)
    if not enabled:
        return
    groups: dict = {}
    for g in games:
        sid = steam_appid(g)
        name = norm(g.get('store_name') or g.get('display_name') or '')
        key = ('id', sid) if sid else ('name', name) if name else None
        if key:
            groups.setdefault(key, []).append(g)
    # A store id and a name can describe the same game: fold name-only
    # groups into the id group with that name.
    by_name = {}
    for key, members in list(groups.items()):
        if key[0] == 'id':
            for m in members:
                by_name.setdefault(norm(m.get('store_name') or m.get('display_name')
                                        or ''), key)
    for key in [k for k in groups if k[0] == 'name']:
        if key[1] in by_name and by_name[key[1]] in groups:
            groups[by_name[key[1]]] += groups.pop(key)
    for members in groups.values():
        if len(members) < 2:
            continue
        members.sort(key=lambda g: (not is_installed(g),
                                    DUP_ORDER.index(g.get('source', 'nexus'))
                                    if g.get('source', 'nexus') in DUP_ORDER else 9,
                                    -(g.get('playtime_minutes') or 0)))
        keep = members[0]
        keep['dup_also'] = sorted({m.get('source', 'nexus') for m in members[1:]}
                                  - {keep.get('source', 'nexus')})
        for m in members[1:]:
            m['dup_of'] = keep['slug']


def one_per_game(games: list[dict]) -> list[dict]:
    """`games` with each game's other copies left out (mark_duplicates);
    the kept row says in `dup_also` which sources had it too. An
    unfinished install stays (it is something to resume or discard, not a
    copy), still marked `dup_of`."""
    mark_duplicates(games)
    return [g for g in games if not g.get('dup_of') or g.get('incomplete')]
