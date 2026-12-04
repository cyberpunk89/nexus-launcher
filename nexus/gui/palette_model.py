"""What the Ctrl+K palette finds, without Qt (w-189).

`Entry` is one thing you can pick; `fuzzy_score` how well a query matches
its words; `rank` the flat list a game's actions use; `grouped` the search's
sections, each capped, ordered by its best hit:

    Actions 3 · Games 5 · Settings 4 · Pages & commands 4 · Categories 4 · Deals 3 · News 3

Actions are Ctrl+K's verbs ("uninstall hades", palette_verbs, w-194): rows
made for the query, handed to grouped, each scored as its game.

With no query: Recent (newest first) then Pages & commands. Deals and News
are other people's titles, so they match only by word starts ("hol kni"),
never by scattered letters."""

from dataclasses import dataclass, field
from typing import Callable

RESULTS = 12                     # rows shown at once (a game's actions: all)
RECENT_MAX = 8

GAMES, SETTINGS, PAGES = "Games", "Settings", "Pages & commands"
CATEGORIES, DEALS, NEWS, RECENT = "Categories", "Deals", "News", "Recent"
ACTIONS = "Actions"
# (title, cap), in the order ties keep.
SECTIONS = ((ACTIONS, 3), (GAMES, 5), (SETTINGS, 4), (PAGES, 4), (CATEGORIES, 4), (DEALS, 3), (NEWS, 3))
SECTION_OF = {'game': GAMES, 'setting': SETTINGS, 'page': PAGES, 'command': PAGES,
              'category': CATEGORIES, 'deal': DEALS, 'news': NEWS, 'verb': ACTIONS}
WORD_PREFIX = frozenset({'deal', 'news'})          # kinds that match by word starts only
KIND_BONUS = {'game': 1.5, 'command': 1.0, 'page': 1.0}


def _norm(s: str) -> str:
    return ''.join(c for c in (s or '').casefold()
                   if c.isalnum() or c.isspace()).strip()


def _score(q: str, t: str) -> float | None:
    """fuzzy_score on text already normalised: `q` without spaces."""
    if not q:
        return 0.0
    if not t:
        return None
    flat = t.replace(' ', '')
    if flat.startswith(q):
        return 100.0 + len(q) / len(flat)
    score, ti, prev, first = 0.0, 0, -2, None
    for ch in q:
        ti = t.find(ch, ti)
        while ti != -1 and t[ti] == ' ':
            ti = t.find(ch, ti + 1)
        if ti == -1:
            return None
        if first is None:
            first = ti
            # A match has to start at a word, or be there as a whole: "ho"
            # finds Hollow Knight and Home, not "debug log".
            if ti and t[ti - 1] != ' ' and q not in flat:
                return None
        score += 3.0 if ti == 0 or t[ti - 1] == ' ' else 0.0
        score += 2.0 if ti == prev + 1 else 0.0
        prev, ti = ti, ti + 1
    if q in flat:
        score += 20.0
    return score - first * 0.1 + len(q) / len(flat)


def fuzzy_score(query: str, text: str) -> float | None:
    """How well `query` matches `text`, or None when it doesn't: every
    letter of the query in order. Contiguous runs, word starts and an early
    first hit score higher; a plain substring beats a scattered match."""
    return _score(_norm(query).replace(' ', ''), _norm(text))


@dataclass
class Entry:
    # game | page | setting | command | action | verb | category | deal | news
    # (| heading | note)
    kind: str
    title: str
    hint: str = ''
    glyph: str = ''
    run: Callable | None = None
    game: dict | None = None
    keywords: str = ''
    enabled: bool = True
    key: str = field(default='')  # remembered for "recent"
    boost: float = 0.0            # added to its score in grouped (a deal on sale)
    preview: str = ''             # a verb's line under the list: what Enter will do
    _ntext: str | None = field(default=None, repr=False, compare=False)
    _nwords: tuple | None = field(default=None, repr=False, compare=False)

    def text(self) -> str:
        return f"{self.title} {self.keywords}"

    def norm(self) -> str:
        """text(), normalised once (a palette scores every entry per key)."""
        if self._ntext is None:
            self._ntext = _norm(self.text())
        return self._ntext

    def title_words(self) -> tuple:
        if self._nwords is None:
            self._nwords = tuple(_norm(self.title).split())
        return self._nwords


class _Query:
    """A query, normalised once for every entry it's scored against."""
    __slots__ = ('blank', 'flat', 'words')

    def __init__(self, query: str):
        n = _norm(query)
        self.blank = not query.strip()
        self.flat = n.replace(' ', '')
        self.words = [w for w in n.split() if w]


def _match(e: Entry, q: _Query, recent) -> float | None:
    """rank's score for one entry (None: no match)."""
    t = e.norm()
    s = _score(q.flat, t)
    if s is None and len(q.words) > 1:
        # "move noc": a command word and a game word both have to match
        # (the first that doesn't ends it: most entries miss on one word).
        s = -5.0
        for w in q.words:
            part = _score(w, t)
            if part is None:
                return None
            s += part
    if s is None:
        return None
    s += 4.0 if e.key in recent else 0.0
    s += KIND_BONUS.get(e.kind, 0.0)
    s -= 0 if e.enabled else 50
    return s


def rank(entries: list[Entry], query: str, recent: list[str] = (),
         limit: int = RESULTS) -> list[Entry]:
    """Best matches first; with no query, recent picks then the list as given."""
    if not query.strip():
        pos = {k: i for i, k in enumerate(recent)}
        return sorted(entries, key=lambda e: pos.get(e.key, len(pos)))[:limit]
    q = _Query(query)
    if not q.flat:
        return []                                 # "-", "!!": nothing to match
    scored = []
    for i, e in enumerate(entries):
        s = _match(e, q, recent)
        if s is not None:
            scored.append((-s, i, e))
    scored.sort(key=lambda x: x[:2])
    return [e for *_x, e in scored[:limit]]


def _word_prefix(e: Entry, q: _Query) -> bool:
    """Every query word starts a word of the title."""
    words = e.title_words()
    return all(any(t.startswith(w) for t in words) for w in q.words)


def grouped(entries: list[Entry], query: str, recent: list[str] = (),
            verbs: list[tuple] = ()) -> list[tuple]:
    """The search's sections: [(title, [Entry])], none empty. With a query,
    each section holds its best hits (capped) and sections go by their best
    hit, ties in SECTIONS order; with none, Recent then Pages & commands.
    `verbs`: [(score, Entry)] already scored (palette_verbs.rows), in Actions."""
    if not query.strip():
        by_key = {e.key: e for e in entries if e.key}
        recent_es = [by_key[k] for k in dict.fromkeys(recent) if k in by_key][:RECENT_MAX]
        seen = {e.key for e in recent_es}
        pages = [e for e in entries if SECTION_OF.get(e.kind) == PAGES and e.key not in seen]
        return [(t, es) for t, es in ((RECENT, recent_es), (PAGES, pages)) if es]
    q = _Query(query)
    if not q.flat:
        return []                                 # only punctuation: nothing found
    recent = set(recent)
    hits: dict[str, list] = {}
    for i, e in enumerate(entries):
        sec = SECTION_OF.get(e.kind, PAGES)
        if e.kind in WORD_PREFIX:
            if not _word_prefix(e, q):
                continue
            s = _match(e, q, recent) or 0.0
        else:
            s = _match(e, q, recent)
            if s is None:
                continue
        if e.kind == 'game' and (e.game or {}).get('installed', True) is not False:
            s += 1.0                              # installed before owned-only
        s += e.boost
        hits.setdefault(sec, []).append((-s, i, e))
    for i, (s, e) in enumerate(verbs):
        hits.setdefault(ACTIONS, []).append((-s, i, e))
    order = {t: n for n, (t, _cap) in enumerate(SECTIONS)}
    caps = dict(SECTIONS)
    out = []
    for sec, rows in hits.items():
        rows.sort(key=lambda x: x[:2])
        out.append((rows[0][0], order[sec], sec, [e for *_x, e in rows[:caps[sec]]]))
    out.sort(key=lambda x: x[:2])
    return [(sec, es) for *_x, sec, es in out]
