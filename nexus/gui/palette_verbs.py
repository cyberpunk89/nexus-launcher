"""Ctrl+K's verbs (w-194), without Qt: a query that starts with a verb
word ("uninstall hades", "move ha", "proton ge 10 hades") also lists that
action for the games it names, in an Actions section above the rest.

    uninstall · move · backup · restore · proton · base

The verb word is typed in full; the words after it name the game, so a
title that starts with one ("Move or Die", "Base") still ranks as a title.
Only what the game's own menu offers is listed (`offered(game)`: the
window's action entries, from game_actions, where the platform and the
busy / playing gates already live), and only for the best few games, so a
keystroke costs one scoring pass more, not a menu per game."""

import heapq
import re
from dataclasses import dataclass

from .palette_model import _match, _norm, _Query, Entry

# verb word -> the game-menu keys it runs (the first one offered wins; an
# unfinished install's menu has discard-incomplete where uninstall would be)
VERBS = {'uninstall': ('uninstall', 'steam-uninstall', 'discard-incomplete'),
         'move': ('move',), 'backup': ('backup-saves',), 'restore': ('restore-saves',),
         'proton': ('set-proton',), 'base': ('follow-base',)}
NOUN = {'uninstall': "Uninstall", 'move': "Move", 'backup': "Back up saves",
        'restore': "Restore saves", 'proton': "Proton version", 'base': "Use my base profile"}
FILLER = frozenset({'saves', 'save', 'profile', 'with'})   # "backup saves hades"
TOP = 3                                  # games a verb is offered for, at most
SEP = "  ·  "                            # a disabled action's label: "Uninstall…  ·  why"


class Sentinel:
    """An action argument no build name or slug can be."""
    __slots__ = ('name',)

    def __init__(self, name: str):
        self.name = name

    def __repr__(self):
        return f"<{self.name}>"


ASK = Sentinel('ask')                    # uninstall & co.: confirm in the modal first
DEFAULT_PROTON = Sentinel('default Proton')   # set-proton: unpin (the CLI's 'default')
CONFIRMED = ('uninstall', 'steam-uninstall', 'discard-incomplete')   # these get ASK


@dataclass(frozen=True)
class Parsed:
    verb: str
    keys: tuple
    # (build, target) readings, best guess first: proton's words may be a
    # build and a game, or all game ("proton 7 days to die"); rows() keeps
    # the one whose target matches a game best. build: a name, DEFAULT_PROTON
    # or None; target: the typed words naming the game ('' while none).
    splits: tuple

    @property
    def target(self) -> str:
        return self.splits[0][1]

    @property
    def build(self):
        return self.splits[0][0]


def _tokens(s: str) -> list[str]:
    """Words split at anything not a letter or digit and between letters
    and digits: "GE-Proton10-3" -> ge proton 10 3."""
    return re.findall(r'[^\W\d_]+|\d+', s.casefold())


def natural_key(name: str) -> list:
    """Sorts "GE-Proton10-3" after "GE-Proton9-20"."""
    return [int(x) if x.isdigit() else x for x in re.split(r'(\d+)', name.casefold())]


def pick_proton(words: list[str], protons) -> tuple[str | None, int]:
    """(the build the leading typed `words` name, how many of them it took):
    the most words whose every part ("ge-proton10": ge, proton, 10) starts a
    word of one installed build's name; of several builds, the newest.
    (None, 0) when the first word names none."""
    toks = [(p, _tokens(p)) for p in protons]
    parts = [_tokens(w) for w in words]
    for k in range(len(words), 0, -1):
        hits = [p for p, ts in toks
                if all(w and all(any(t.startswith(x) for t in ts) for x in w)
                       for w in parts[:k])]
        if hits:
            return max(hits, key=natural_key), k
    return None, 0


def parse(query: str, protons=(), allowed=None) -> Parsed | None:
    """The verb and the game words of a query, or None when it doesn't
    start with a verb word (or one not in `allowed`, the verbs this machine
    offers). `protons`: installed build names (proton's version words; none
    yet while they load)."""
    raw = [w for w in query.split() if _norm(w)]          # as typed, punctuation-only gone
    if not raw:
        return None
    verb = _norm(raw[0])
    if verb not in VERBS or (allowed is not None and verb not in allowed):
        return None
    rest = raw[1:]
    while rest and _norm(rest[0]) in FILLER:
        rest = rest[1:]
    words = [_norm(w) for w in rest]                      # what names the game

    def target(i: int, j: int | None = None) -> str:
        return ' '.join(words[i:j])
    if verb == 'move' and 'to' in words[1:]:
        return Parsed(verb, VERBS[verb], ((None, target(0, words.index('to', 1))),))
    if verb != 'proton' or not words:
        return Parsed(verb, VERBS[verb], ((None, target(0)),))
    splits = []
    build, k = pick_proton(rest, protons)
    if build:
        splits.append((build, target(k)))
    if words[0] == 'default':
        splits.append((DEFAULT_PROTON, target(1)))
    # No build named (or the names not loaded yet): the game may start at
    # any word ("proton ge 10 hades" still finds Hades).
    splits += [(None, target(i)) for i in range(len(words))]
    return Parsed(verb, VERBS[verb], tuple(splits))


def _title(key: str, name: str, build=None) -> str:
    if key == 'set-proton':
        return (f"Play {name} with the default Proton" if build is DEFAULT_PROTON else
                f"Play {name} with {build}" if build else f"Proton version for {name}…")
    return {'uninstall': f"Uninstall {name}…", 'steam-uninstall': f"Uninstall {name} in Steam…",
            'discard-incomplete': f"Discard {name}'s unfinished install…",
            'move': f"Move {name} to another drive…", 'backup-saves': f"Back up {name}'s saves",
            'restore-saves': f"Restore {name}'s saves…",
            'follow-base': f"Put {name} on my base profile"}[key]


def preview(key: str, name: str, build=None, current: str | None = None) -> str:
    """The line under the list for a verb row: what Enter will do."""
    if key == 'set-proton':
        if not build:
            return f"Choose a Proton for {name}…"
        what = "the default Proton" if build is DEFAULT_PROTON else build
        return f"Play {name} with {what} from now on" + (f" (now: {current})" if current
                                                          else "")
    return {'uninstall': f"Uninstall {name}: asks first, with a save backup and its "
                         "snapshots as options",
            'steam-uninstall': f"Uninstall {name} through Steam: asks here first, then "
                               "Steam asks too",
            'discard-incomplete': f"Discard {name}'s unfinished install: asks first",
            'move': f"Move {name} to another drive: choose the folder next",
            'backup-saves': f"Copy {name}'s saves into a new save backup now",
            'restore-saves': f"Put a save backup of {name} back: choose which one",
            'follow-base': f"Play {name} with your base launch profile"}[key]


def _best(target: str, entries: list[Entry], top: int) -> list[tuple]:
    """The `top` games `target` matches best: [(-score, index, Entry)]."""
    q = _Query(target)
    if not q.flat:
        return []
    scored = []
    for i, e in enumerate(entries):
        if e.kind != 'game' or e.game is None:
            continue
        s = _match(e, q, ())
        if s is None:
            continue
        if e.game.get('installed', True) is not False:
            s += 1.0                                     # as grouped() ranks games
        scored.append((-s, i, e))
    return heapq.nsmallest(top, scored, key=lambda x: x[:2])


def rows(parsed: Parsed | None, entries: list[Entry], offered, run,
         top: int = TOP) -> list[tuple[float, Entry]]:
    """The Actions rows for a parsed verb: [(score, Entry)], each scored as
    its game would be, so grouped() places the section against the rest.
    Of proton's readings, the one whose target matches a game best (the
    first on a tie). `offered(game)` gives the game's action entries (asked
    for the `top` best games only); `run(key, game, arg)` runs one. A verb
    with no game yet gives one note saying what to type."""
    if parsed is None:
        return []
    best, build, seen = [], None, set()
    for b, target in parsed.splits:
        if not target or target in seen:            # a tie keeps the first anyway
            continue
        seen.add(target)
        hits = _best(target, entries, top)
        if hits and (not best or hits[0][0] < best[0][0]):
            best, build = hits, b
    if not best:
        if not all(t for _b, t in parsed.splits):      # no game words yet
            return [(0.0, Entry('note', f"{NOUN[parsed.verb]}: type a game's name",
                                enabled=False))]
        return []
    out = []
    for neg, _i, e in best:
        g = e.game
        acts = {a.key: a for a in offered(g)}
        key = next((k for k in parsed.keys if k in acts), None)
        if key is None:
            continue                                     # not something this game offers
        a = acts[key]
        name = g.get('display_name') or e.title
        b = build if key == 'set-proton' else None
        arg = ASK if key in CONFIRMED else b
        why = '' if a.enabled else a.title.partition(SEP)[2]
        out.append((-neg, Entry(
            'verb', _title(key, name, b), why, a.glyph,
            lambda k=key, g=g, arg=arg: run(k, g, arg), g, enabled=a.enabled,
            preview=f"Not now: {why}" if why else preview(key, name, b, g.get('proton')))))
    return out
