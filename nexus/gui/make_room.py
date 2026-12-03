"""Make room before an install (w-192): when a game won't fit (the disk
forecast, the Grab sheet, the Install page), offer the library's games to
remove so it does, least recently played first, from `nexus-cli
--make-room` (pipeline.room_plan). Confirming runs the usual `--uninstall
SLUG --yes --save-backup` jobs one at a time (snapshots kept) and stops at
the first that fails, or at a pick that became busy meanwhile. Then it asks
the CLI again and says either "Space is free" with the caller's next step
(Install now, Get it now), or how much is still missing: in the modal while
it is still open, else as a toast. It never starts an install itself.

The picker (design Option B): the in-window Modal, wide, with a RoomPanel
as its body: per short drive a meter zoomed to the room needed and a grid
of cover tiles (tick, size, last played, saves), in sections Ticked for
you / Also on <drive> / Can't go now. While the games go, the same modal
shows only them, each with its step; the results are the standard 440
modal. Theatre uses its own modal at THEATRE_SCALE, the pad moving over
the tiles (A ticks, Y removes)."""

from PyQt6.QtCore import pyqtSignal, QEvent, QObject, QRectF, Qt, QTimer
from PyQt6.QtGui import QFont, QPainter, QPainterPath, QPen
from PyQt6.QtWidgets import QFrame, QHBoxLayout, QPushButton, QVBoxLayout, QWidget

from nexus import pipeline

from .common import alive, CLI
from .fmt import fmt_bytes, fmt_relative
from .pipeline_view import CardArt, repolish, role_color, RoomMeter
from .theme import FONTS, FS, G, P, R, SP

# Why a game can't go now, in words (`--make-room` marks these; listed, not offered).
BLOCKED = {'in use': "in use", 'steam': "quit Steam first"}
SAVES = {'found': "saves found", 'none': "no saves found", 'unknown': "saves unknown"}
BIN = "goes to the Recycle Bin, frees space when emptied"
# Pipeline card states whose game must not be touched (its files are being written).
HANDS_OFF = ('downloading', 'verifying', 'installing', 'updating', 'finishing')
PICK_W = 1000              # the picker modal's width (scaled; narrower on a small window)
THEATRE_W = 4000           # Theatre: as wide as the screen allows
TILE_W = 132              # a cover tile's width (2:3), at the modal's scale
THEATRE_TILE_W = 170      # Theatre's, in px: the board's, so a row fits a TV
RING = 6                   # room around a cover for the focus ring (3 px, 3 px off)


def games(n: int) -> str:
    return f"{n} game{'s' if n != 1 else ''}"


def row_text(r: dict) -> str:
    """"Alpha · 31.2 GB · played 3mo ago · saves found" (a tile's
    accessible name and tooltip)."""
    played = fmt_relative(r.get('last_played'))
    parts = [r.get('title') or r['slug'], fmt_bytes(r.get('bytes')),
             f"played {played}" if played else "never played"]
    if r.get('why') in BLOCKED:
        parts.append(BLOCKED[r['why']])
    elif r.get('trash'):
        parts.append(BIN)
    elif r.get('saves') in SAVES:
        parts.append(SAVES[r['saves']])
    return " · ".join(parts)


def played_line(r: dict) -> str:
    played = fmt_relative(r.get('last_played'))
    return f"Played {played}" if played else "Never played"


def saves_pill(r: dict) -> tuple[str, str, str]:
    """(text, glyph, state) of a tile's pill."""
    if r.get('why') in BLOCKED:
        text = BLOCKED[r['why']]
        return text[:1].upper() + text[1:], G['lock'], ''
    if r.get('trash'):
        return "Recycle Bin", G['trash'], ''
    if r.get('saves') == 'found':
        return "Saves found", G['save'], 'success'
    if not r.get('last_played'):
        return "Nothing to back up", '', ''
    if r.get('saves') == 'unknown':
        return "Saves unknown", G['warn'], 'warning'
    return "No saves found", G['warn'], 'warning'


def frees(rows, ticks) -> int:
    """What the ticked rows free (the Recycle Bin's: nothing yet)."""
    return sum(r.get('bytes') or 0 for r in rows if r['slug'] in ticks and not r.get('trash'))


# ---- the panel ----
class RoomPill(QFrame):
    """A small capsule: an icon and a word, in a state's colours (QSS)."""

    def __init__(self, scale: float = 1.0):
        super().__init__()
        self.setObjectName("RoomPill")
        self._sc = lambda v: int(v * scale)      # noqa: E731
        lay = QHBoxLayout(self)
        lay.setContentsMargins(self._sc(SP['2']), 0, self._sc(SP['2']), 0)
        lay.setSpacing(self._sc(SP['1']))
        self.icon = icon_label('', self._sc(12))
        lay.addWidget(self.icon)
        self.text = plain_label('', "RoomPillText")
        lay.addWidget(self.text)
        self.full = ''
        self.max_w = 0                           # a tile's width: longer words end in …

    def set(self, text: str, glyph: str = '', state: str = ''):
        self.full = text
        role = {'success': 'success', 'warning': 'warning', 'accent': 'accent',
                'danger': 'danger'}.get(state, 'subtext')
        set_icon_label(self.icon, glyph, self._sc(12), role)
        self.icon.setVisible(bool(glyph))
        self.text.setText(text)
        if self.property('state') != state:
            self.setProperty('state', state)
            repolish(self)
            repolish(self.text)
        self.fit()

    def fit(self, max_w: int | None = None):
        if max_w is not None:
            self.max_w = max_w
        if not self.max_w:
            return
        self.text.ensurePolished()
        lay = self.layout()
        room = self.max_w - lay.contentsMargins().left() - lay.contentsMargins().right() \
            - ((self._sc(12) + lay.spacing()) if self.icon.isVisibleTo(self) else 0)
        shown = self.text.fontMetrics().elidedText(self.full, Qt.TextElideMode.ElideRight,
                                                   max(0, room))
        self.text.setText(shown)
        self.setToolTip(self.full if shown != self.full else '')


class RoomDot(QWidget):
    """A key's swatch: a dot in a palette role, or the "fits here" mark."""

    def __init__(self, role: str, mark: bool = False, scale: float = 1.0):
        super().__init__()
        self.role, self.mark = role, mark
        n = int(SP['2'] * scale)
        self.setFixedSize(max(2, n // 4) if mark else n, int(SP['2_5'] * scale) if mark else n)

    def paintEvent(self, ev):
        pt = QPainter(self)
        pt.setRenderHint(QPainter.RenderHint.Antialiasing)
        pt.setPen(Qt.PenStyle.NoPen)
        pt.setBrush(role_color(self.role))
        r = QRectF(self.rect())
        if self.mark:
            pt.drawRect(r)
        else:
            pt.drawEllipse(r)
        pt.end()


class RoomGauge(QFrame):
    """One drive's numbers: "26.8 GB freed of 25.8 GB needed", a pill
    (Enough / Short by…), the RoomMeter and its key."""

    def __init__(self, scale: float = 1.0):
        super().__init__()
        self.setObjectName("ModalWell")
        sc = lambda v: int(v * scale)            # noqa: E731
        lay = QVBoxLayout(self)
        m = sc(SP['4'])
        lay.setContentsMargins(m, m, m, m)
        lay.setSpacing(sc(SP['3']))
        top = QHBoxLayout()
        top.setSpacing(sc(SP['2']))
        self.big = plain_label('', "RoomBig")
        top.addWidget(self.big, 0, Qt.AlignmentFlag.AlignBaseline)
        self.of = plain_label('', "RoomOf")
        top.addWidget(self.of, 0, Qt.AlignmentFlag.AlignBaseline)
        top.addStretch()
        self.pill = RoomPill(scale)
        top.addWidget(self.pill, 0, Qt.AlignmentFlag.AlignVCenter)
        lay.addLayout(top)
        self.meter = RoomMeter(scale=scale)
        lay.addWidget(self.meter)
        keys = QHBoxLayout()
        keys.setSpacing(sc(SP['3']))
        self.keys = []
        for role in ('success', 'accent', 'accent_16'):
            keys.addLayout(self._key(RoomDot(role, scale=scale), sc))
        keys.addStretch()
        keys.addLayout(self._key(RoomDot('text', True, scale), sc))
        self.mark_key = self.keys.pop()
        lay.addLayout(keys)

    def _key(self, dot, sc):
        box = QHBoxLayout()
        box.setSpacing(sc(SP['1_5']))
        box.addWidget(dot, 0, Qt.AlignmentFlag.AlignVCenter)
        text = plain_label('', "RoomKey")
        box.addWidget(text)
        self.keys.append((dot, text))
        return box

    def set(self, big: str, of: str, pill: tuple, segs: list, mark: int, mark_text: str):
        """`segs`: (bytes, role, key text) left to right; `mark`: where it fits."""
        self.big.setText(big)
        self.of.setText(of)
        self.pill.set(*pill)
        self.meter.set_meter([(b, role) for b, role, _t in segs], mark)
        for i, (dot, text) in enumerate(self.keys):
            seg = segs[i] if i < len(segs) else None
            dot.setVisible(seg is not None)
            text.setVisible(seg is not None)
            if seg is not None:
                dot.role = seg[1]
                dot.update()
                text.setText(seg[2])
        self.mark_key[1].setText(mark_text)

    def texts(self) -> list[str]:
        """What it says, for tests: the numbers, the pill and the key."""
        return [self.big.text(), self.of.text(), self.pill.full] \
            + [t.text() for d, t in self.keys if not t.isHidden()] + [self.mark_key[1].text()]


class RoomCover(CardArt):
    """A tile's cover, 2:3, and what is painted over it: the tick box (a
    lock when it can't go), the size badge, the ticked border, the focus
    ring and, while it goes, its step."""

    def __init__(self, tile: 'RoomTile', scale: float, width: int):
        self.tile, self.scale = tile, scale
        self.ring = int(RING * scale)
        w, h = width, width * 3 // 2
        super().__init__(tile, (w + 2 * self.ring, h + 2 * self.ring))
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

    def art_size(self):
        return self.width() - 2 * self.ring, self.height() - 2 * self.ring

    def _sc(self, v) -> int:
        return int(v * self.scale)

    def paintEvent(self, ev):
        t = self.tile
        pt = QPainter(self)
        pt.setRenderHint(QPainter.RenderHint.Antialiasing)
        art = QRectF(self.rect()).adjusted(self.ring, self.ring, -self.ring, -self.ring)
        rad = float(self._sc(R['tile']))
        pt.setOpacity(0.45 if t.locked else 1.0)
        self.paint_art(pt, art)
        bw = float(self._sc(2))
        edge = art.adjusted(bw / 2, bw / 2, -bw / 2, -bw / 2)
        pt.setPen(QPen(role_color('accent' if t.on else 'border_card'), bw))
        pt.setBrush(Qt.BrushStyle.NoBrush)
        pt.drawRoundedRect(edge, rad - bw / 2, rad - bw / 2)
        if t.step:
            path = QPainterPath()
            path.addRoundedRect(art, rad, rad)
            pt.fillPath(path, role_color('tile_scrim'))
        self._tick(pt, art)
        self._badge(pt, art)
        pt.setOpacity(1.0)
        if t.step:
            self._step(pt, art)
        if t.hasFocus():
            inset = self._sc(3) / 2
            ring = QRectF(self.rect()).adjusted(inset, inset, -inset, -inset)
            pt.setPen(QPen(role_color('accent'), float(self._sc(3))))
            pt.setBrush(Qt.BrushStyle.NoBrush)
            pt.drawRoundedRect(ring, rad + self.ring / 2, rad + self.ring / 2)
        pt.end()

    def _icon_font(self, px: int) -> QFont:
        f = QFont(FONTS.icon)
        f.setPixelSize(max(6, px))
        return f

    def _tick(self, pt: QPainter, art: QRectF):
        t = self.tile
        n = float(self._sc(20))
        box = QRectF(art.left() + self._sc(SP['2']), art.top() + self._sc(SP['2']), n, n)
        if t.locked:
            pt.setFont(self._icon_font(self._sc(16)))
            pt.setPen(role_color('text'))
            pt.drawText(box, Qt.AlignmentFlag.AlignCenter, G['lock'])
            return
        rad = float(self._sc(R['sm']))
        if t.on:
            pt.setPen(Qt.PenStyle.NoPen)
            pt.setBrush(role_color('accent'))
            pt.drawRoundedRect(box, rad, rad)
            pt.setFont(self._icon_font(self._sc(14)))
            pt.setPen(role_color('on_accent'))
            pt.drawText(box, Qt.AlignmentFlag.AlignCenter, G['check'])
        else:
            # The board's outlined box, on a dim wash so it reads on any cover.
            bw = float(self._sc(2))
            pt.setPen(QPen(role_color('muted'), bw))
            pt.setBrush(role_color('scrim_badge'))
            pt.drawRoundedRect(box.adjusted(bw / 2, bw / 2, -bw / 2, -bw / 2), rad, rad)

    def _badge(self, pt: QPainter, art: QRectF):
        f = QFont(self.font())
        f.setPixelSize(self._sc(FS['xs']))
        f.setWeight(QFont.Weight.DemiBold)
        pt.setFont(f)
        text = fmt_bytes(self.tile.row.get('bytes'))
        fm = pt.fontMetrics()
        h = float(fm.height() + self._sc(SP['0_5']) * 2)
        w = float(fm.horizontalAdvance(text) + self._sc(SP['2']) * 2)
        m = self._sc(SP['2'])
        r = QRectF(art.right() - m - w, art.bottom() - m - h, w, h)
        pt.setPen(Qt.PenStyle.NoPen)
        pt.setBrush(role_color('scrim_badge'))
        pt.drawRoundedRect(r, h / 2, h / 2)
        pt.setPen(role_color('text'))
        pt.drawText(r, Qt.AlignmentFlag.AlignCenter, text)

    def _step(self, pt: QPainter, art: QRectF):
        glyph, text = self.tile.step
        pt.setFont(self._icon_font(self._sc(22)))
        pt.setPen(role_color('text'))
        mid = art.center().y()
        gh = float(self._sc(26))
        pt.drawText(QRectF(art.left(), mid - gh, art.width(), gh),
                    Qt.AlignmentFlag.AlignCenter, glyph)
        f = QFont(self.font())
        f.setPixelSize(self._sc(FS['xs']))
        f.setWeight(QFont.Weight.DemiBold)
        pt.setFont(f)
        pad = self._sc(SP['2'])
        pt.drawText(QRectF(art.left() + pad, mid + self._sc(SP['1']), art.width() - 2 * pad,
                           art.height() / 2 - pad),
                    Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop
                    | Qt.TextFlag.TextWordWrap, text)


class RoomTile(QPushButton):
    """One game in the picker: its cover (tick, size), name, last played and
    saves pill. A click, Enter or a pad's A asks to toggle it (the panel's
    `toggled`); one that can't go now stays dimmed with its reason."""

    def __init__(self, row: dict, game: dict | None, scale: float = 1.0,
                 section: str | None = None, width: int = 0):
        super().__init__()
        self.setObjectName("RoomTile")
        self.row, self.slug = row, row['slug']
        self.full = row_text(row)
        self.locked = row.get('why') in BLOCKED
        self.on = False
        self.step = None                         # (glyph, text) while it goes
        sc = lambda v: int(v * scale)            # noqa: E731
        self.setCursor(Qt.CursorShape.ArrowCursor if self.locked
                       else Qt.CursorShape.PointingHandCursor)
        self.setAccessibleName(self.full)
        self.setToolTip(self.full)
        lay = QVBoxLayout(self)
        ring = int(RING * scale)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(sc(SP['1_5']))
        if section is not None:
            # Its section's name over the first tile of each (Ticked for you,
            # Also on /games, Can't go now); '' over the rest keeps them level.
            self.section = ElideLabel(section.upper(), "SheetSection")
            self.section.setContentsMargins(ring, 0, ring, 0)
            lay.addWidget(self.section)
        self.cover = RoomCover(self, scale, width or int(TILE_W * scale))
        lay.addWidget(self.cover)
        text = QVBoxLayout()
        text.setContentsMargins(ring, 0, ring, 0)
        text.setSpacing(sc(SP['1_5']))
        self.name = ElideLabel(row.get('title') or self.slug, "RoomName")
        text.addWidget(self.name)
        self.line = ElideLabel(played_line(row), "RoomLine")
        text.addWidget(self.line)
        prow = QHBoxLayout()
        prow.setContentsMargins(0, 0, 0, 0)
        self.pill = RoomPill(scale)
        self.pill.set(*saves_pill(row))
        prow.addWidget(self.pill)
        prow.addStretch()
        text.addLayout(prow)
        lay.addLayout(text)
        self.setFixedWidth(self.cover.width())
        self.pill.fit(self.cover.width() - 2 * ring)
        for w in self.findChildren(QWidget):
            w.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.cover.set_game(row.get('title') or self.slug, game)

    def sizeHint(self):
        return self.layout().sizeHint()

    def set_width(self, w: int):
        """A narrower cover (2:3), so the grid fits the window's height."""
        c = self.cover
        c._size = (w + 2 * c.ring, w * 3 // 2 + 2 * c.ring)
        c.restyle()
        self.setFixedWidth(c.width())
        self.pill.fit(c.width() - 2 * c.ring)
        self.updateGeometry()

    def set_on(self, on: bool):
        if on != self.on:
            self.on = on
            self.cover.update()

    def set_step(self, step: tuple | None, line: str, pill: tuple):
        self.step = step
        self.line.setText(line)
        self.pill.set(*pill)
        self.cover.update()

    def focusInEvent(self, ev):
        super().focusInEvent(ev)
        self.cover.update()

    def focusOutEvent(self, ev):
        super().focusOutEvent(ev)
        self.cover.update()

    def paintEvent(self, ev):
        pass                                     # the cover and labels are the tile


class RoomPanel(QWidget):
    """The Make room modal's body (the PlayTogetherForm pattern: signals to
    the owner, never a reference to the modal). `set_plan(drives, ticks,
    game)` builds the picker; `set_ticks(ticks)` updates it in place (focus
    stays); `set_removing(drives, rows, game)` swaps to the games going and
    `set_progress(done, current, step)` moves them along. Signals:
    `toggled(slug)` (a tile asked), `relayout` (the body changed size)."""
    toggled = pyqtSignal(str)
    relayout = pyqtSignal()

    def __init__(self, scale: float = 1.0, art_of=None, tile_w: int = 0):
        super().__init__()
        self.scale = scale
        self.tile_w = self.base_w = tile_w or int(TILE_W * scale)
        self._sc = lambda v: int(v * scale)      # noqa: E731
        self._art_of = art_of or (lambda slug: None)
        self.drives: list[dict] = []
        self.rows: list[dict] = []               # removing: the games going, in order
        self.game = ''
        self.tiles: dict[str, RoomTile] = {}
        self.gauges: dict[str, RoomGauge] = {}
        self.ticks: set[str] = set()
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(0, 0, 0, 0)
        self.lay.setSpacing(self._sc(SP['4']))

    # ---- building ----
    def _reset(self):
        clear_layout(self.lay)
        self.tiles, self.gauges = {}, {}

    def _grid(self, rows: list[dict], sections: dict | None = None) -> QWidget:
        """The tiles in one wrapping grid (it reflows with the modal's width);
        `sections`: slug -> the section name its tile starts, for the picker."""
        host = QWidget()
        flow = FlowLayout(host, 0, max(0, self._sc(SP['4']) - 2 * int(RING * self.scale)))
        tiles = []
        for r in rows:
            sec = None if sections is None else sections.get(r['slug'], '')
            t = RoomTile(r, self._art_of(r['slug']), self.scale, sec, self.tile_w)
            t.clicked.connect(self._clicked)
            self.tiles[r['slug']] = t
            tiles.append(t)
        flow.add_widgets(tiles)
        return host

    def _add(self, w: QWidget):
        self.lay.addWidget(w)
        w.show()

    def set_plan(self, drives: list[dict], ticks, game: str = ''):
        """The picker: per drive (a heading when there are two or more) its
        gauge, then Ticked for you / Also on <drive> / Can't go now. A
        section's tiles keep their place when ticks change."""
        self._reset()
        self.drives, self.game, self.ticks, self.rows = drives, game, set(ticks), []
        multi = len(drives) > 1
        for d in drives:
            if multi:
                self._add(plain_label(f"On {d['mount']}", "RoomDrive"))
            if not d['rows']:
                self._add(plain_label(f"Nothing Nexus installed on {d['mount']} can go.",
                                      "ModalText", wrap=True))
                continue
            g = RoomGauge(self.scale)
            self.gauges[d['drive']] = g
            self._add(g)
            groups = (("Ticked for you", [r for r in d['rows'] if r.get('pick')]),
                      (f"Also on {d['mount']}", [r for r in d['rows'] if not r.get('pick')
                                                 and r.get('why') not in BLOCKED]),
                      ("Can't go now", [r for r in d['rows'] if r.get('why') in BLOCKED]))
            groups = [(text, rows) for text, rows in groups if rows]
            self._add(self._grid([r for _t, rows in groups for r in rows],
                                 {rows[0]['slug']: text for text, rows in groups}))
        binned = [r.get('title') or r['slug'] for d in drives for r in d['rows']
                  if r.get('trash') and r.get('why') not in BLOCKED]
        if binned:
            one = len(binned) == 1
            note = QHBoxLayout()
            note.setSpacing(self._sc(SP['2']))
            note.addWidget(icon_label(G['info'], self._sc(14), P['muted']), 0,
                           Qt.AlignmentFlag.AlignTop)
            note.addWidget(plain_label(
                f"{', '.join(binned)} {'goes' if one else 'go'} to the Recycle Bin: "
                f"{'it frees' if one else 'they free'} space only once the bin is emptied, "
                f"so {'it is' if one else 'they are'}n't counted.", "ModalSub", wrap=True), 1)
            self.lay.addLayout(note)
        self.lay.addStretch()
        self.set_ticks(ticks)

    def set_ticks(self, ticks):
        self.ticks = set(ticks)
        for slug, t in self.tiles.items():
            t.set_on(slug in self.ticks)
        for d in self.drives:
            g = self.gauges.get(d['drive'])
            if g is None:
                continue
            free, need = d.get('free') or 0, d.get('need') or 0
            freed = frees(d['rows'], self.ticks)
            pill = (("Enough", G['check'], 'success') if freed >= need else
                    (f"Short by {fmt_bytes(need - freed)}", G['warn'], 'warning'))
            g.set(fmt_bytes(freed), f"freed of {fmt_bytes(need)} needed", pill,
                  [(free, 'success', f"Free now {fmt_bytes(free)}"),
                   (freed, 'accent', f"Ticked {fmt_bytes(freed)}")],
                  free + need, self._fits())

    def _fits(self) -> str:
        return f"{self.game} fits here" if self.game else "It fits here"

    def set_removing(self, drives: list[dict], rows: list[dict], game: str = ''):
        """The games going, each with its step, under their drive's gauge."""
        self._reset()
        self.drives, self.rows, self.game = drives, list(rows), game
        slugs = {r['slug'] for r in rows}
        for d in drives:
            mine = [r for r in rows if r['slug'] in {x['slug'] for x in d['rows']}]
            if not mine:
                continue
            g = RoomGauge(self.scale)
            self.gauges[d['drive']] = g
            self._add(g)
            self._add(self._grid(mine))
        for t in self.tiles.values():
            t.set_on(t.slug in slugs)
            t.setEnabled(False)                  # nothing to tick now: focus stays on Hide
        self.lay.addStretch()
        self.set_progress([], rows[0]['slug'] if rows else None, '')

    def set_progress(self, done, current: str | None, step: str = ''):
        """`done`: the slugs removed; `current`: the one going now; `step`:
        what it does (empty: backing up its saves, then removing)."""
        done, n = set(done), len(self.rows)
        for i, r in enumerate(self.rows, 1):
            t = self.tiles.get(r['slug'])
            if t is None:
                continue
            if r['slug'] in done:
                t.set_step((G['check'], "Removed"), "Removed",
                           ("In the Recycle Bin", G['trash'], '') if r.get('trash')
                           else ("Freed", G['check'], 'success'))
            elif r['slug'] == current:
                saves = r.get('saves') == 'found'
                t.set_step((G['spinner'], step or ("Backing up saves then removing" if saves
                                                   else "Removing")),
                           f"{i} of {n}", ("Backing up saves", G['save'], 'accent') if saves
                           else ("Removing", G['trash'], 'accent'))
            else:
                t.set_step((G['clock'], "Waiting"), f"{i} of {n}", ("Waiting", '', ''))
        for d in self.drives:
            g = self.gauges.get(d['drive'])
            if g is None:
                continue
            mine = [r for r in self.rows if r['slug'] in {x['slug'] for x in d['rows']}]
            gone = frees([r for r in mine if r['slug'] in done], done)
            to_go = frees([r for r in mine if r['slug'] not in done],
                          {r['slug'] for r in mine})
            free, need = d.get('free') or 0, d.get('need') or 0
            k = sum(1 for r in mine if r['slug'] in done)
            g.set(fmt_bytes(gone), f"freed of {fmt_bytes(need)} needed",
                  (f"{k} of {len(mine)} done", '', 'accent'),
                  [(free, 'success', f"Free before {fmt_bytes(free)}"),
                   (gone, 'accent', f"Freed {fmt_bytes(gone)}"),
                   (to_go, 'accent_16', f"Still to go {fmt_bytes(to_go)}")],
                  free + need, self._fits())

    def fit(self, over: int, least: int):
        """Tiles shorter by `over` px (the body overflows the modal by that
        much), or taller when it is negative (the window grew), between
        `least` and the width they were built at; then each pill elided
        again in the shell's own type (polished by now)."""
        if not self.tiles:
            return
        w = max(least, min(self.base_w, self.tile_w - (over * 2 + 2) // 3))
        for t in self.tiles.values():
            t.pill.fit()
        if w == self.tile_w:
            return
        self.tile_w = w
        for t in self.tiles.values():
            t.set_width(w)
        for host in {t.parentWidget() for t in self.tiles.values()}:
            host.layout().invalidate()
        self.relayout.emit()

    def _clicked(self):
        t = self.sender()
        if isinstance(t, RoomTile) and t.isEnabled():
            self.toggled.emit(t.slug)

    def first_tile(self) -> 'RoomTile | None':
        return next(iter(self.tiles.values()), None)


class MakeRoom(QObject):
    """The Make room modal and its uninstall chain, one per window (a child
    of it, so the jobs' finished signal never reaches a dead object).

    open(needs, then, title): `needs` are {path, short_by, incoming} (where
    it must fit, by how much it is short, what is coming in: the margin's
    base); `then` is (label, fn) for the last question once there is room,
    a function returning that (or None) asked once the removals are done,
    or None; `title`, the game it makes room for (the header says so)."""

    def __init__(self, win):
        super().__init__(win)
        self.win = win
        self.needs: list[dict] = []
        self.then = None
        self.title = ''
        self.plan: dict | None = None
        self.ticks: set[str] = set()
        self.queue: list[dict] = []
        self.going: list[dict] = []            # the picks the chain removes, in order
        self.removed: list[str] = []
        self.done: list[str] = []              # their slugs
        self.job = None
        self.current: dict | None = None     # the pick the job removes
        self.before: dict = {}               # drive -> free before the removals
        self.short: dict = {}                # drive -> how much it was short
        self.where: dict = {}                # drive -> its path and mount
        self.panel: RoomPanel | None = None
        win.jobs.finished.connect(self._job_finished)

    # ---- asking the CLI ----
    def _modal(self):
        """The modal in view now (Theatre's or the desktop's)."""
        return self.win._modal()

    def keep(self) -> list[str]:
        """Games that must stay: running, launching, busy with a job, or
        written to by a download or an install in flight."""
        w = self.win
        out = {g['slug'] for g in w._games if g.get('playing') or g.get('launching')}
        out |= set(w.jobs.busy_slugs())
        out |= {c['slug'] for c in (w.downloads.data.get('pipeline') or [])
                if c.get('slug') and c.get('state') in HANDS_OFF}
        return sorted(out)

    def args(self) -> list[str]:
        pairs = [f"{n['path']}={pipeline.room_need(n['short_by'], n.get('incoming'))}"
                 for n in self.needs]
        keep = self.keep()
        return ['--make-room', *pairs] + (['--keep', ','.join(keep)] if keep else []) \
            + ['--json']

    def busy(self) -> bool:
        return self.job is not None or bool(self.queue)

    def open(self, needs: list, then=None, title: str = ''):
        if self.busy():
            self.win.toast("Still making room — wait for the removals to finish.",
                           'info', None, 4000)
            return
        if not needs or not all(n.get('path') for n in needs):
            self.win.toast("Couldn't tell which drive that is.", 'warn', None, 5000)
            return
        self.needs = [dict(n) for n in needs]
        self.then = then
        self.title = title or ''
        cli_json(self.args(), self._got, 120000)

    def _got(self, data, err):
        if not alive(self):
            return
        drives = (data or {}).get('drives')
        if drives is None:
            self.win.toast(f"Couldn't look for games to remove — {err or 'it failed'}",
                           'error', None, 6000)
            return
        if not drives:
            self.win.toast("Couldn't tell which drive that is.", 'warn', None, 5000)
            return
        self.plan = data
        self.before = {d['drive']: d.get('free') for d in drives}
        self.short = {d['drive']: sum(int(self.needs[i].get('short_by') or 0)
                                      for i in d.get('of') or () if i < len(self.needs))
                      for d in drives}
        self.where = {d['drive']: {'path': d.get('path'), 'mount': d.get('mount')}
                      for d in drives}
        self.ticks = {s for d in drives for s in d['picks']}
        self.removed, self.done, self.going = [], [], []
        self.show()

    # ---- the picker ----
    def freed(self, d: dict) -> int:
        """What the ticked rows of a drive free (the Recycle Bin's: nothing yet)."""
        return frees(d['rows'], self.ticks)

    def _ours(self) -> bool:
        """This feature's modal is still up (the user didn't close it or
        open another over it)."""
        p = self.panel
        return p is not None and alive(p) and p.isVisible()

    def picking(self) -> bool:
        """The picker is up (the pad's Y removes the ticked games)."""
        return self._ours() and not self.panel.rows

    def _ticked(self) -> list[dict]:
        return [r for d in self.plan['drives'] for r in d['rows'] if r['slug'] in self.ticks]

    def remove_label(self) -> str:
        rows = self._ticked()
        if not rows:
            return "Remove"
        return f"Remove {games(len(rows))} · {fmt_bytes(frees(rows, self.ticks))}"

    def _header(self) -> str:
        return f"Make room for {self.title}" if self.title else "Make room"

    def show(self):
        drives = self.plan['drives']
        if not any(d['need'] for d in drives):
            self._done("There's room for it already.", asked=True)
            return
        m = self._modal()
        self.panel = panel = RoomPanel(m.scale, self._art, self._tile_w())
        panel.set_plan(drives, self.ticks, self.title)
        where = " · ".join(d['mount'] for d in drives)
        sub = (f"On {where} · least recently played first · ticked: the fewest that "
               "cover it")
        self.win.open_modal(
            self._header(), panel, self.remove_label(), self.confirm, glyph=G['storage'],
            sub=sub, danger=True, cancel_first=False, badge='dusk', cancel="Not now",
            note="Saves are backed up before each game goes. Snapshots are kept.",
            width=THEATRE_W if self.win._theatre else PICK_W,
            can_submit=self._can_remove, focus=panel.first_tile(), primary_glyph=G['trash'])
        # The panel dies with the modal's body, first: bound methods only.
        panel.toggled.connect(self.toggle)
        panel.toggled.connect(m.touched)
        panel.relayout.connect(m.relayout)
        self._fit(m, panel)
        if not getattr(m, '_room_watched', False):       # once per modal (each shell's)
            m._room_watched = True
            m.installEventFilter(self)

    def _fit(self, m, panel):
        """The grid from the window's height: tiles shorter until the body
        fits the modal (a TV in Theatre, a small window), not below 3/4."""
        for w in (panel, *panel.findChildren(QWidget)):
            w.ensurePolished()                   # the shell's type sizes, before measuring
        m.relayout()
        mm = m.card.layout().contentsMargins()
        w = m.card.maximumWidth() - mm.left() - mm.right()    # set by the modal just now
        h = panel.heightForWidth(w) if panel.hasHeightForWidth() else -1
        # The body's room: the modal's cap (85 % of the window) less its
        # header and footer.
        room = int(m.height() * 0.85) - (m.card.height() - m.scroll.maximumHeight())
        panel.fit((h if h > 0 else panel.sizeHint().height()) - room, panel.base_w * 3 // 4)

    def eventFilter(self, obj, ev):
        # The window (so the modal) resized while the picker is up: fit the
        # grid again once the modal has placed its card (its own resize
        # event comes after this filter).
        if ev.type() == QEvent.Type.Resize and self.picking() \
                and obj is self._modal():
            QTimer.singleShot(0, self._refit)
        return False

    def _refit(self):
        if self.picking():
            self._fit(self._modal(), self.panel)

    def _tile_w(self) -> int:
        return THEATRE_TILE_W if self.win._theatre else 0

    def _can_remove(self) -> bool:
        return bool(self.plan) and bool(self._ticked())

    def _art(self, slug: str):
        try:
            return self.win.game(slug)
        except (KeyError, AttributeError):
            return None

    def _blocked(self):
        self.win.toast("That game can't go now.", 'info', None, 3000)

    def toggle(self, slug: str):
        row = next((r for d in (self.plan or {}).get('drives') or () for r in d['rows']
                    if r['slug'] == slug), None)
        if row is None:
            return
        if row.get('why') in BLOCKED:
            self._blocked()
            return
        self.ticks ^= {slug}
        if self._ours():
            self.panel.set_ticks(self.ticks)
            self._modal().set_primary(self.remove_label())
        self.win._update_hints()

    def close(self):
        if self._ours():
            self._modal().cancel()

    # ---- removing ----
    def confirm(self):
        rows = self._ticked()
        if not rows:
            return
        self.queue, self.going, self.removed, self.done = list(rows), list(rows), [], []
        m = self._modal()
        self.panel = panel = RoomPanel(m.scale, self._art, self._tile_w())
        panel.set_removing(self.plan['drives'], rows, self.title)
        self.win.open_modal(
            "Making room", panel, '', None, glyph=G['storage'], badge='dusk', cancel="Hide",
            sub=self._progress_sub(), note="You can close this; you'll be told when it's done.",
            width=THEATRE_W if self.win._theatre else PICK_W // 5 * 3)
        panel.relayout.connect(m.relayout)
        self._fit(m, panel)
        self._next()

    def _progress_sub(self) -> str:
        n = len(self.going)
        return f"Removing {min(len(self.done) + 1, n)} of {n} · one game at a time"

    def _progress(self):
        """While the chain runs: what goes now, in the modal if it's still up."""
        if not self._ours():
            return
        self.panel.set_progress(self.done, self.current['slug'] if self.current else None)
        self._modal().restate(sub=self._progress_sub())

    def _next(self):
        if not self.queue:
            self.current = None
            self.win.reload_library()
            cli_json(self.args(), self._rechecked, 120000)
            return
        r = self.queue.pop(0)
        self.current = {'slug': r['slug'], 'title': r.get('title') or r['slug']}
        argv = [*CLI, *uninstall_argv(r['slug'], True, False)]
        queued = self.win.jobs.find(argv)            # asked for elsewhere already: that one
        if queued is None and r['slug'] in self.keep():
            self._stop(f"{self.current['title']} is in use now (running, busy or being "
                       "written to).")
            return
        self.job = queued or Job(argv, f"Uninstalling {self.current['title']}", r['slug'],
                                 'task')
        if queued is None:
            self.win.jobs.submit(self.job)
        self._progress()

    def _job_finished(self, job):
        if job is not self.job:
            return
        self.job = None
        if job.state == 'done':
            self.removed.append(self.current['title'])
            self.done.append(self.current['slug'])
            self._next()
            return
        self._stop(f"Couldn't remove {self.current['title']}: {job.step}.", job)

    def _stop(self, why: str, job=None):
        self.queue = []
        if self.removed:
            self.win.reload_library()
        done = (f" {', '.join(self.removed)} {'was' if len(self.removed) == 1 else 'were'} "
                "removed first.") if self.removed else ""
        actions = [("Show log", lambda: self.win._open_job(job))] if job is not None else []
        self._say("Making room stopped", f"{why} Nothing else was removed.{done}", actions,
                  'warn', sub="Nothing else was removed")

    def _say(self, title: str, text: str, actions: list, kind: str = 'info', sub: str = ''):
        """A result: the standard modal while ours is still up, else a toast
        with the same actions (never reopened over what the user went to).
        The first action is the primary; with none, OK."""
        if not self._ours():
            self.win.toast(f"{title} — {text}", kind, actions or None, 0)
            return
        self.panel = None
        label, fn = actions[0] if actions else ("OK", None)
        glyph, badge = {'success': (G['check'], 'tide'), 'warn': (G['warn'], 'dawn'),
                        'error': (G['fail'], 'ember')}.get(kind, (G['info'], 'dusk'))
        if title == "Making room stopped":
            glyph, badge = G['warn'], 'ember'
        self.win.open_modal(title, None, label, fn, text=text, sub=sub, glyph=glyph,
                            badge=badge, cancel="Not now" if actions else '')

    def _rechecked(self, data, err):
        if not alive(self):
            return
        got = {d['drive']: d for d in (data or {}).get('drives') or ()}
        left, unknown = {}, []
        for drive, short in self.short.items():
            d = got.get(drive)
            if d is None or d.get('free') is None or self.before.get(drive) is None:
                unknown.append(drive)             # not seen again: never "free"
                left[drive] = short
                continue
            left[drive] = max(0, short - (d['free'] - self.before[drive]))
        short = sum(left.values())
        removed = f"Removed {', '.join(self.removed)}." if self.removed else ""
        if not short:
            frees_now = [f"{fmt_bytes(got[k]['free'])} free on {got[k].get('mount') or k} now"
                         for k in left if k in got and got[k].get('free') is not None]
            self._done(removed, sub=" · ".join(frees_now))
            return
        self.needs = [{'path': self.where[k]['path'], 'short_by': v,
                       'incoming': max((n.get('incoming') or 0) for n in self.needs)}
                      for k, v in left.items() if v and self.where.get(k, {}).get('path')]
        why = (f"Couldn't check the free space again ({err or 'no answer'})."
               if unknown else "The drive gained less than they took (snapshots are kept, "
                               "and free space is an estimate).")
        mounts = [self.where.get(k, {}).get('mount') for k, v in left.items() if v]
        self._say(f"Still short by {fmt_bytes(short)}", f"{removed} {why}".strip(),
                  [("Make room…", self._again)] if self.needs else [], 'warn',
                  sub="on " + ", ".join(m for m in mounts if m) if any(mounts) else '')

    def _again(self):
        self.open(self.needs, self.then, self.title)

    def _done(self, said: str, asked: bool = False, sub: str = ''):
        """Space is free: the caller's next step, asked, never started.
        `asked`: right after the user asked (nothing was short), so the
        modal is the answer."""
        then = self.then() if callable(self.then) else self.then
        title = "Space is free" + (f" · {then[0]}" if then else "")
        kept = [r.get('title') or r['slug'] for r in self.going
                if r['slug'] in self.done and r.get('saves') == 'found']
        if kept and not asked:
            said += (f" {kept[0]}'s saves are backed up" if len(kept) == 1
                     else " Their saves are backed up") + "; snapshots are kept."
        if self.title:
            said = f"{said} {self.title} fits now.".strip()
        if asked:
            self.panel = None
            self.win.open_modal(title, None, then[0] if then else "OK",
                                then[1] if then else None, text=said, glyph=G['check'],
                                badge='tide', cancel="Not now" if then else '')
            return
        self._say(title, said, [then] if then else [], 'success', sub=sub)


from .details import ElideLabel  # noqa: E402
from .jobs import cli_json, Job  # noqa: E402
from .widgets import (clear_layout, FlowLayout, icon_label, plain_label,  # noqa: E402
    set_icon_label)
from .win_actions import uninstall_argv  # noqa: E402
