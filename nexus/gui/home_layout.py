"""The Home dashboard's layout model, without Qt: which widgets there are, a
saved layout made valid (dash_normalize), and where each one goes on the grid."""

from nexus import smart

from .layouts import dash_preset
from .grid_flow import move_target
from .widget_spec import dash_tables, SPEC, SPECS


DASH_SPAN = {'small': 1, 'tall': 1, 'wide': 2, 'full': 99, 'cinematic': 99, 'banner': 99}
DASH_ROWS = {'tall': 2}                 # grid rows a size covers (default 1)
# Sizes, options, labels, placement and For you feeds come from one WidgetSpec
# per widget (widget_spec.py, w-136); KINDS keeps the default order.
_T = dash_tables(SPECS)
DASH_KINDS = _T['KINDS']
DASH_SIZES = _T['SIZES']
DASH_DEFAULT_SIZE = _T['DEFAULT_SIZE']
# Widgets folded into another: a saved layout's first one becomes the new
# widget in its place (so it doesn't jump to the end).
DASH_MERGED = {'activity': 'system', 'storage': 'system', 'health': 'system',
               'proton': 'system', 'jump': 'stage', 'playtime': 'week', 'surprise': 'pick',
               'daily': 'pick'}
# `owned` (In your library) became the Smart shelf rule 'owned' and `facts`
# (Library facts) was dropped (w-166): dash_normalize handles both
# (_fold_owned; unknown ids are dropped), so neither has an entry above.
# Merged widgets that are shown even when the old one was hidden: the Stage
# takes the hero's place, which was always there (w-85).
DASH_MERGED_SHOWN = {'stage'}
# Widgets added later that belong next to a related one rather than last.
DASH_PLACE_AFTER = _T['PLACE_AFTER']
# Per-widget options checked like sizes: the first value is the default and
# a bad one falls back to it (w-85, w-90). The Stage's Pinned art also keeps
# a `pin` (the game's slug) on its item, checked in dash_normalize.
DASH_OPTIONS = _T['OPTIONS']
# The edit bar's "Style:" button names (a kind listed here gets the button).
DASH_STYLE_LABELS = _T['STYLE_LABELS']
# The edit bar's "Background:" button names (w-90); 'surface' is shown as Plain.
DASH_BG_LABELS = _T['BG_LABELS']
PIN_MAX = 80                         # a pinned game's slug, at most this long
# {event or kind: the kinds it refreshes}: a spec's `feeds` (w-138).
FED_BY = _T['FED_BY']
# Refreshes of these mean For you now's moments may have moved too.
FORYOU_FEEDS = set(SPEC['foryou'].feeds)


def fed(kinds) -> set:
    """`kinds` plus every kind fed by any of them."""
    out = set(kinds)
    for k in kinds:
        out |= FED_BY.get(k, set())
    return out


def _dash_shelf(value) -> str:
    """The smart shelf the Home widget shows (an item's `shelf` key): a
    rule, or `user:<id>` for a shelf you built (w-51; checked when shown)."""
    ok = value in smart.WIDGET_RULES or (smart.is_user(value) and len(value) <= 40)
    return value if ok else smart.WIDGET_DEFAULT


def _user_shelf(hub, key) -> dict | None:
    """A shelf you built (w-51) by its `user:<id>` key, unless removed."""
    s = smart.find_user(getattr(getattr(hub, 'prefs', None), 'smart_shelves', ()), key)
    return s if s and not s['removed'] else None


def dash_shelf_label(hub, value) -> str:
    """The Home widget's shelf as Customise names it."""
    mine = _user_shelf(hub, value)
    if mine:
        return smart.title_of(mine)
    rule = _dash_shelf(value)
    return smart.label(f'smart:{smart.WIDGET_DEFAULT if smart.is_user(rule) else rule}')


def _dash_options(wid: str, it: dict) -> dict:
    """The widget's DASH_OPTIONS keys from a saved item, each checked."""
    return {key: (it.get(key) if it.get(key) in ok else ok[0])
            for key, ok in DASH_OPTIONS.get(wid, {}).items()}


def dash_kind_defaults() -> list[dict]:
    """Every widget with its DASH_KINDS size and hidden flag, in DASH_KINDS
    order: what a saved layout gains for a widget it doesn't have yet."""
    return [{'id': k, 'size': d, 'hidden': h, **({'shelf': _dash_shelf(None)} if k == 'smart'
                                                 else {}), **_dash_options(k, {})}
            for k, _s, d, h in DASH_KINDS]


def dash_default() -> list[dict]:
    """Home with nothing saved, and Reset layout: the Cinematic preset (w-92)."""
    return dash_preset('cinematic')


def stage_height(size: str, viewport_h: int, style: str = 'row', bg: str = 'art') -> int:
    """The Stage's height for a size in a Home viewport this tall: tall but
    never the whole screen, so the next row always peeks. Clean (w-90) has
    no row on the art: shorter, so the Continue shelf under it shows whole
    at 850 px; off the art (gradient, Plain) shorter still (the caller keeps
    it at least as tall as its layout needs)."""
    if size == 'banner':
        return 250
    if size == 'wide':
        return max(320, min(420, viewport_h - 360))
    if style == 'clean':
        return 320 if bg in ('gradient', 'surface') else max(400, min(540, viewport_h - 320))
    return max(480, min(610, viewport_h - 290))


def stage_pin(value) -> str | None:
    """A pinned game's slug as saved, or None when it isn't one."""
    if isinstance(value, str) and 0 < len(value) <= PIN_MAX and value.isprintable() \
            and value.strip() == value:
        return value
    return None


def _fold_owned(items: list[dict]) -> list[dict]:
    """In your library became the Smart shelf rule 'owned' (w-166). A saved
    `owned` goes. When it was shown and the layout has no shown Smart shelf,
    the Smart shelf takes its place showing that rule; with a shown Smart
    shelf already, that one stays as it is (a widget cannot show two rules).
    Idempotent."""
    if not any(it.get('id') == 'owned' for it in items):
        return items
    shown = any(it.get('id') == 'owned' and not it.get('hidden') for it in items)
    take = shown and not any(it.get('id') == 'smart' and not it.get('hidden') for it in items)
    out, placed = [], False
    for it in items:
        if it.get('id') == 'owned':
            if take and not placed:
                placed = True
                out.append({'id': 'smart', 'size': 'full', 'hidden': False, 'shelf': 'owned'})
        elif not (take and it.get('id') == 'smart'):
            out.append(it)
    return out


def _fold_daily(items: list[dict]) -> list[dict]:
    """Game of the day became Pick for me's style 'today' (w-164). The first
    `daily` becomes `pick` where it stood (size small, hidden when every
    Game of the day was, style 'today'). A layout that already has a Pick keeps
    it as it is, and its place: the saved Game of the day only goes, except that
    a shown one turns a hidden Pick on, as today's pick. Idempotent."""
    dailies = [it for it in items if it.get('id') == 'daily']
    if not dailies:
        return items
    shown = any(not d.get('hidden') for d in dailies)
    has_pick = any(it.get('id') == 'pick' for it in items)
    out, placed = [], False
    for it in items:
        if it.get('id') == 'daily':
            if not has_pick and not placed:
                out.append({'id': 'pick', 'size': 'small', 'hidden': not shown, 'style': 'today'})
                placed = True
        elif it.get('id') == 'pick' and shown and it.get('hidden') and not placed:
            placed = True
            out.append({**it, 'hidden': False, 'style': 'today'})
        else:
            out.append(it)
    return out


def _fold_wishlist(items: list[dict]) -> list[dict]:
    """Wishlist deals and Upcoming became one Wishlist card, kind `deals`
    (w-163). The first of the two in the layout stays where it is with its
    size (an Upcoming turns into `deals`); the other goes. Hidden only when
    every one of them was. Idempotent."""
    olds = [it for it in items if it.get('id') in ('deals', 'upcoming')]
    if not any(it.get('id') == 'upcoming' for it in olds):
        return items
    first = olds[0]
    out = []
    for it in items:
        if it is first:
            out.append({**it, 'id': 'deals', 'hidden': all(o.get('hidden') for o in olds)})
        elif it.get('id') not in ('deals', 'upcoming'):
            out.append(it)
    return out


DASH_VERSION = 2   # 2: the Stage moved to the top (w-86); renames to new kinds are not gated


def dash_normalize(items, version: int = DASH_VERSION) -> list[dict]:
    """A saved layout made safe: unknown widgets dropped, bad sizes fixed,
    merged widgets (DASH_MERGED) replaced in place by the one they became,
    and widgets added since it was saved put in (next to their DASH_PLACE_AFTER
    anchor, else at the end) with their defaults. A layout saved before version 2
    also gets the Stage moved to the top; every other widget keeps its place."""
    items = [it for it in (items if isinstance(items, list) else []) if isinstance(it, dict)]
    if not items:
        return dash_default()                 # nothing saved: the Cinematic preset
    items = _fold_wishlist(_fold_owned(_fold_daily(items)))
    legacy: dict[str, list[dict]] = {}
    for it in items:
        if it.get('id') in DASH_MERGED:
            legacy.setdefault(DASH_MERGED[it['id']], []).append(it)
    out, seen = [], set()
    for it in items:
        wid = it.get('id')
        if wid in DASH_MERGED:
            wid = DASH_MERGED[wid]
            if wid in seen:
                continue
            olds = legacy[wid]
            it = {'id': wid, 'size': None, 'hidden': wid not in DASH_MERGED_SHOWN
                  and all(o.get('hidden') for o in olds)}
        if wid not in DASH_SIZES or wid in seen:
            continue
        seen.add(wid)
        size = it.get('size')
        out.append({'id': wid,
                    'size': size if size in DASH_SIZES[wid] else DASH_DEFAULT_SIZE[wid],
                    'hidden': bool(it.get('hidden'))})
        if wid == 'smart':
            out[-1]['shelf'] = _dash_shelf(it.get('shelf'))
        out[-1].update(_dash_options(wid, it))
        if wid == 'stage' and out[-1]['bg'] == 'pinned':
            pin = stage_pin(it.get('pin'))
            if pin is None:
                out[-1]['bg'] = 'art'            # Pinned art without a game: Game art
            else:
                out[-1]['pin'] = pin
    last: dict[str, str] = {}             # anchor -> the newest widget put after it
    for d in dash_kind_defaults():
        if d['id'] in seen:
            continue
        anchor = DASH_PLACE_AFTER.get(d['id'])
        # After the anchor, and after the new ones already put there, so two
        # new widgets for one anchor keep their DASH_KINDS order.
        after = last.get(anchor, anchor)
        at = next((i for i, o in enumerate(out) if o['id'] == after), None)
        if at is None:
            out.append(d)
        else:
            out.insert(at + 1, d)
            last[anchor] = d['id']
        seen.add(d['id'])
    if version < 2:
        at = next((i for i, o in enumerate(out) if o['id'] == 'stage'), None)
        if at:
            out.insert(0, out.pop(at))
    return out


def dash_cols(width: int) -> int:
    # Three at most: cards stay readable and the default layout packs evenly.
    return 3 if width >= 1100 else 2 if width >= 700 else 1


def dash_grid(items, cols: int, skip=()) -> list[tuple[str, int, int, int, int]]:
    """Row-wise flow of the visible widgets: (id, row, col, span, rows). A
    widget that doesn't fit what's left of a row starts the next one, so the
    order you set is the order you read. A Tall one covers two rows; the
    cursor skips the cells under it and never goes back to fill holes. Tall
    is one row in a single column, and beside the Stage (w-91 fixes that
    row's height to the art)."""
    out, taken, row, col = [], set(), 0, 0
    srow = None
    for it in items:
        if it.get('hidden') or it['id'] in skip:
            continue
        span = min(DASH_SPAN.get(it['size'], 1), cols)
        while True:
            if col and col + span > cols:
                row, col = row + 1, 0
            if any((row, c) in taken for c in range(col, col + span)):
                col += 1
                if col >= cols:
                    row, col = row + 1, 0
                continue
            break
        if it['id'] == 'stage':
            srow = row
        rows = DASH_ROWS.get(it['size'], 1)
        if cols == 1 or (srow is not None and row == srow and it['id'] != 'stage'):
            rows = 1
        out.append((it['id'], row, col, span, rows))
        for r in range(row, row + rows):
            taken.update((r, c) for c in range(col, col + span))
        col += span
        if col >= cols:
            row, col = row + 1, 0
    return out


def dash_place_first(items, wid: str, size: str | None = None) -> list[dict]:
    """`items` with widget `wid` shown at the top of the grid: first, or
    right under the Stage when the Stage leads (it is the page's top), in
    `size` when given and allowed. Every other widget keeps its order."""
    items = [dict(i) for i in items]
    it = next((i for i in items if i.get('id') == wid), None)
    if it is None:
        it = next((d for d in dash_kind_defaults() if d['id'] == wid), None)
        if it is None:
            return items
        it = dict(it)
    else:
        items.remove(it)
    it['hidden'] = False
    if size in DASH_SIZES.get(wid, ()):
        it['size'] = size
    at = 1 if items and items[0].get('id') == 'stage' and not items[0].get('hidden') else 0
    items.insert(at, it)
    return items


def dash_pack(items, cols: int, skip=()) -> list[tuple[str, int, int, int]]:
    """dash_grid without the row span: (id, row, col, span)."""
    return [(k, r, c, s) for k, r, c, s, _n in dash_grid(items, cols, skip)]


def dash_move(items, wid: str, direction: str, cols: int, skip=(), placed=None) -> list[dict]:
    """Move one widget: left/right swap it with its visible neighbour. Up/down
    with the last `placed` (the Packed grid, w-156) go before the card above it
    or after the card below it in its column; without it, to the row above/below
    (dash_grid), under the same column."""
    items = [dict(it) for it in items]
    vis = [i for i, it in enumerate(items) if not it.get('hidden') and it['id'] not in skip]
    pos = next((i for i in vis if items[i]['id'] == wid), None)
    if pos is None:
        return items
    k = vis.index(pos)
    if direction in ('left', 'right'):
        j = k - 1 if direction == 'left' else k + 1
        if 0 <= j < len(vis):
            a, b = vis[k], vis[j]
            items[a], items[b] = items[b], items[a]
        return items
    if placed:
        tid = move_target(placed, wid, direction)
        if tid is None or not any(it['id'] == tid for it in items):
            return items
        me = items.pop(pos)
        t = next(i for i, it in enumerate(items) if it['id'] == tid)
        items.insert(t if direction == 'up' else t + 1, me)
        return items
    packed = dash_grid(items, cols, skip)
    where = {i: (r, c, n) for i, r, c, _s, n in packed}
    r, c, n = where[wid]
    target_row = r - 1 if direction == 'up' else r + n
    # What covers that row (a tall from above counts), apart from my own row.
    row_items = [(i, cc, ss) for i, rr, cc, ss, nn in packed
                 if rr != r and rr <= target_row < rr + nn]
    if not row_items:
        return items
    # The widget in that row under our column (or the nearest one).
    tid = min(row_items, key=lambda t: 0 if t[1] <= c < t[1] + t[2] else
              min(abs(t[1] - c), abs(t[1] + t[2] - 1 - c)) + 1)[0]
    me = items.pop(pos)
    t = next(i for i, it in enumerate(items) if it['id'] == tid)
    items.insert(t if direction == 'up' else t + 1, me)
    return items


ADD_KEEP, ADD_END = None, '\x00end'     # dash_add's `before`: its saved place, or last


def dash_add(items, kind: str, size: str, before=ADD_KEEP) -> list[dict]:
    """The Customise gallery adds `kind` (w-158): shown, at `size` when its
    spec allows it (else the size it had, else its default), its other
    options kept. `before` an id on the list puts it there, ADD_END last;
    ADD_KEEP (or an id not on the list) leaves it where it was saved. A kind
    missing from the list joins it."""
    items = [dict(i) for i in items]
    pos = next((n for n, i in enumerate(items) if i['id'] == kind), None)
    if pos is None:
        it = next((dict(i) for i in dash_kind_defaults() if i['id'] == kind), None)
        if it is None:
            return items
        items.append(it)
        pos = len(items) - 1
    it = items[pos]
    sizes = DASH_SIZES.get(kind, ('small',))
    it['size'] = size if size in sizes else it.get('size') if it.get('size') in sizes \
        else DASH_DEFAULT_SIZE.get(kind, sizes[0])
    it['hidden'] = False
    if before == ADD_END:
        items.append(items.pop(pos))
    elif before is not None and before != kind and any(i['id'] == before for i in items):
        me = items.pop(pos)
        items.insert(next(n for n, i in enumerate(items) if i['id'] == before), me)
    return items
