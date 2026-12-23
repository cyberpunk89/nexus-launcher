"""Rows of games that page sideways (ShelfRow), and the Library's Browse parts
made of them: category strips, the group kickers and the head."""

from PyQt6.QtCore import pyqtSignal, QEasingCurve, QEvent, QPoint, QPropertyAnimation, Qt
from PyQt6.QtGui import QBrush, QColor, QFont, QLinearGradient, QPainter
from PyQt6.QtWidgets import (QFrame, QHBoxLayout, QPushButton, QScrollArea, QSizePolicy,
    QVBoxLayout, QWidget)

from .. import categories
from .theme import FONTS, G, GRAD, jp_text, LOOK, MS, P, R, scaled, SP, TILE_LIFT


def shelf_page_target(value: int, maximum: int, viewport_w: int, pitch: int,
                      direction: int) -> int:
    """Where a shelf scrolls for one arrow press: a viewport's worth of whole
    tiles in `direction` (-1 / +1), snapped to the tile pitch, clamped."""
    if maximum <= 0:
        return 0
    if pitch <= 0:
        step = max(1, viewport_w)
        return max(0, min(maximum, value + direction * step))
    step = max(1, viewport_w // pitch) * pitch
    target = round((value + direction * step) / pitch) * pitch
    return max(0, min(maximum, target))


class _EdgeFade(QWidget):
    """Soft fade over a shelf edge, hinting that there's more that way."""

    def __init__(self, parent, side: str):
        super().__init__(parent)
        self.side = side
        self.role = 'bg'              # the colour it fades into; 'scrim' over art (the Stage)
        # Or one end of a GRAD pair, (name, 0 or 1): the Stage's accent
        # gradient (w-90) is a different colour at each edge.
        self.grad: tuple[str, int] | None = None
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

    def color(self) -> QColor:
        return QColor(GRAD[self.grad[0]][self.grad[1]] if self.grad else P[self.role])

    def paintEvent(self, ev):
        pt = QPainter(self)
        g = QLinearGradient(0.0, 0.0, float(self.width()), 0.0)
        solid = self.color(); solid.setAlphaF(0.85)
        clear = self.color(); clear.setAlphaF(0.0)
        g.setColorAt(0.0, solid if self.side == 'left' else clear)
        g.setColorAt(1.0, clear if self.side == 'left' else solid)
        pt.fillRect(self.rect(), QBrush(g))
        pt.end()


class _ShelfScroll(QScrollArea):
    """A plain vertical wheel belongs to the page (scrolling a shelf sideways
    under the cursor is a common annoyance); horizontal wheel / Shift+wheel
    scroll the shelf."""

    def wheelEvent(self, ev):
        d = ev.angleDelta()
        if d.x() == 0 and not (ev.modifiers() & Qt.KeyboardModifier.ShiftModifier):
            ev.ignore()
            return
        bar = self.horizontalScrollBar()
        bar.setValue(bar.value() - (d.x() or d.y()))
        ev.accept()


class ShelfRow(QWidget):
    """A titled row of tiles that pages sideways with ‹ › buttons instead of
    a scrollbar. Keyboard/controller focus moving along the row scrolls it
    smoothly so the focused tile is always in view. With `menu`, a round ⋮
    sits before "See all" (so "See all" lines up on every row) and asks for
    the row's menu at a global point. `look` (glyph, colour role[, px]) puts
    a collection's icon before the title."""
    see_all = pyqtSignal()
    menu_asked = pyqtSignal(QPoint)
    focused = pyqtSignal(object)              # a tile of this row got focus
    hovered = pyqtSignal(object)              # the mouse came onto a tile
    unhovered = pyqtSignal(object)            # ... and left it

    def __init__(self, title: str, tile_w: int, kind: str = 'cover', count: int | None = None,
                 see_all: bool = False, menu: bool = False, tip: str = '',
                 look: tuple | None = None, tile_h: int | None = None):
        super().__init__()
        self.title = title
        self.smart: str | None = None             # a smart shelf's key (HomeView sets it)
        self.key: str | None = None               # its category (Browse, w-99): KeepPlace
        self.look = look
        self._want: int | None = None             # an offset to come back to (KeepPlace)
        self.tile_w, self.kind = tile_w, kind
        tile_h = tile_h or (int(tile_w * 9 / 16) if kind == 'wide' else int(tile_w * 3 / 2))
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(SP['2'])
        # The head (title, count, ⋮, See all) is a widget: a row led by a
        # spine (w-115) hides it, the spine carries all of it.
        self.head = QWidget()
        head = QHBoxLayout(self.head)
        head.setContentsMargins(0, 0, 0, 0)
        head.setSpacing(SP['2'])
        if look:
            head.addWidget(icon_label(look[0], look[2] if len(look) > 2 else 16, P[look[1]]),
                           0, Qt.AlignmentFlag.AlignVCenter)
        name = self.name_label = label(title, "ShelfTitle")
        name.setToolTip(tip)
        self._title_link = see_all            # the title opens the page too (w-98)
        if see_all:
            name.setCursor(Qt.CursorShape.PointingHandCursor)
        head.addWidget(name)
        self.kicker = None                    # the event's Japanese kicker (w-199)
        self.count_label = None
        if count:
            c = self.count_label = label(str(count), "ShelfCount")
            head.addWidget(c, 0, Qt.AlignmentFlag.AlignBottom)
        head.addStretch()
        if menu:
            m = icon_button(G['more'], "Shelf options", 28, "Ghost", round_=True)
            m.clicked.connect(lambda: self.menu_asked.emit(
                m.mapToGlobal(QPoint(0, m.height()))))
            self.btn_menu = m
            head.addWidget(m)
        if see_all:
            b = QPushButton("See all")
            b.setObjectName("Ghost")
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(self.see_all)
            head.addWidget(b)
        lay.addWidget(self.head)

        self.body = QWidget()
        self.body.setFixedHeight(tile_h + TILE_LIFT)
        self.scroll = _ShelfScroll(self.body)
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        host = QWidget()
        self.row = QHBoxLayout(host)
        self.row.setContentsMargins(0, 0, 0, 0)
        self.row.setSpacing(SP['3'])
        self.scroll.setWidget(host)
        self.fades = {side: _EdgeFade(self.body, side) for side in ('left', 'right')}
        self.prev = icon_button(G['chevron_left'], "Previous", 40, "ShelfArrow")
        self.next = icon_button(G['chevron_right'], "Next", 40, "ShelfArrow")
        for btn, d in ((self.prev, -1), (self.next, 1)):
            btn.setParent(self.body)
            btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)     # D-pad moves along tiles
            btn.clicked.connect(lambda _=False, d=d: self.page(d))
        self.bar = self.scroll.horizontalScrollBar()
        self.bar.valueChanged.connect(self._sync_arrows)
        self.bar.rangeChanged.connect(self._range_changed)
        self._anim = QPropertyAnimation(self.bar, b"value", self)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.body.installEventFilter(self)
        lay.addWidget(self.body)
        self.tiles: list[GameTile] = []
        self.spine: 'SpineCard | None' = None   # the row's lead card (Browse, w-115)
        self.cards: list[QWidget] = []          # a strip's category cards
        if see_all:                           # last: eventFilter needs the parts above
            name.installEventFilter(self)

    @property
    def pitch(self) -> int:
        return self.tile_w + self.row.spacing()

    def mark_resume(self):
        """This is a Continue / Jump back in row: it wears the worn event's
        Japanese `resume` kicker beside its title while jp_accents is on."""
        self.is_resume = True
        self.sync_kicker()

    def sync_kicker(self):
        text = jp_text('resume') if getattr(self, 'is_resume', False) else ''
        if not text:
            if self.kicker is not None:
                self.kicker.hide()
            return
        if self.kicker is None:
            k = self.kicker = label("", "AdventKicker")
            self.head.layout().insertWidget(self.head.layout().indexOf(self.name_label) + 1, k,
                                            0, Qt.AlignmentFlag.AlignBottom)
        f = QFont(self.kicker.font())
        f.setFamily(FONTS.jp)
        self.kicker.setFont(f)
        self.kicker.setText(text)
        self.kicker.show()

    def set_spine(self, spine: 'SpineCard'):
        """Lead the row with `spine` (before any tile is added): it sits
        first in the row, scrolls with it and is the row's first stop. The
        head hides, and the row's ⋮ is the spine's."""
        self.spine = spine
        self.row.insertWidget(0, spine, 0, Qt.AlignmentFlag.AlignBottom)
        spine.installEventFilter(self)
        spine.opened.connect(self.see_all)
        spine.menu_asked.connect(self.menu_asked)
        self.btn_menu = spine.btn_menu
        self.head.hide()

    def stops(self) -> list[QWidget]:
        """What the focus moves along: the spine, the tiles, the cards."""
        return ([self.spine] if self.spine is not None else []) + list(self.tiles) \
            + list(self.cards)

    def first_stop(self) -> QWidget | None:
        """Where a jump into the row lands: its first stop, else its ⋮."""
        s = self.stops()
        return s[0] if s else getattr(self, 'btn_menu', None)

    def set_empty(self, text: str):
        """No tiles: a muted line instead of a tile-high gap (beside the
        spine when the row has one)."""
        if self.spine is not None:
            self.row.addWidget(label(text, "Muted"), 0, Qt.AlignmentFlag.AlignVCenter)
            return
        self.body.hide()
        self.layout().addWidget(label(text, "Muted"))

    def add(self, tile: 'GameTile'):
        self.row.addWidget(tile)
        tile.installEventFilter(self)
        self.tiles.append(tile)

    def finish(self):
        self.row.addStretch()

    def set_title(self, title: str, tip: str = ''):
        """A new name for the row (a shelf renamed): the row stays."""
        self.title = title
        if self.name_label.text() != title:
            self.name_label.setText(title)
        self.name_label.setToolTip(tip)
        if self.spine is not None and self.spine.title != title:
            self.spine.set_title(title)

    def set_games(self, games: list[dict], make, count: int | None = None):
        """Point the row at `games` (a refresh): the tiles of games still in
        it are kept and re-pointed at the fresh dicts, `make(game)` makes the
        missing ones. The same games in the same order touch no layout.
        `count`: what the count says when the row shows only some (a cap)."""
        if [t.game.get('slug') for t in self.tiles] == [g['slug'] for g in games]:
            for t, g in zip(self.tiles, games):
                t.set_game(g)
        else:
            spare: dict[str, list[GameTile]] = {}
            for t in self.tiles:
                spare.setdefault(t.game.get('slug'), []).append(t)
            while self.row.count():
                self.row.takeAt(0)              # tiles stay children of the row
            if self.spine is not None:          # the spine stays first
                self.row.addWidget(self.spine, 0, Qt.AlignmentFlag.AlignBottom)
            self.tiles = []
            for g in games:
                pool = spare.get(g['slug'])
                if pool:
                    t = pool.pop(0)
                    t.set_game(g)
                    self.row.addWidget(t)
                    self.tiles.append(t)
                else:
                    self.add(make(g))
            for pool in spare.values():
                for t in pool:
                    t.hide()                    # gone now, not at the next event loop
                    t.deleteLater()
            self.finish()
        if self.count_label is not None:
            self.count_label.setText(str(len(games) if count is None else count))

    def page(self, direction: int):
        self.scroll_to(shelf_page_target(self.bar.value(), self.bar.maximum(),
                                         self.scroll.viewport().width(), self.pitch, direction))

    def scroll_to(self, value: int):
        self._anim.stop()
        self._anim.setDuration(anim_ms(MS['shelf']))
        if self._anim.duration() == 0:
            self.bar.setValue(value)
            return
        self._anim.setStartValue(self.bar.value())
        self._anim.setEndValue(value)
        self._anim.start()

    def _range_changed(self, _lo, hi):
        if self._want is not None:                # laid out now: go back there
            self.bar.setValue(min(self._want, hi))
            if hi >= self._want:
                self._want = None
        self._sync_arrows()

    def restore_offset(self, value: int):
        self._want = value or None
        self.bar.setValue(value)

    def _sync_arrows(self):
        v, mx = self.bar.value(), self.bar.maximum()
        for side, btn, on in (('left', self.prev, v > 0), ('right', self.next, v < mx)):
            btn.setVisible(on)
            self.fades[side].setVisible(on)

    def eventFilter(self, obj, ev):
        if obj is self.body and ev.type() == QEvent.Type.Resize:
            w, h = self.body.width(), self.body.height()
            self.scroll.setGeometry(0, 0, w, h)
            fw = 56
            self.fades['left'].setGeometry(0, 0, fw, h)
            self.fades['right'].setGeometry(w - fw, 0, fw, h)
            y = (h - self.prev.height()) // 2
            self.prev.move(SP['2'], y)
            self.next.move(w - self.next.width() - SP['2'], y)
            for wdg in (*self.fades.values(), self.prev, self.next):
                wdg.raise_()
            self._sync_arrows()
        elif obj is self.name_label and ev.type() == QEvent.Type.MouseButtonRelease \
                and ev.button() == Qt.MouseButton.LeftButton and self._title_link \
                and self.name_label.rect().contains(ev.position().toPoint()):
            self.see_all.emit()
        elif ev.type() == QEvent.Type.FocusIn and obj in self.tiles:
            self._reveal(obj)
            self.focused.emit(obj)
        elif ev.type() == QEvent.Type.FocusIn and (obj is self.spine or obj in self.cards):
            self._reveal(obj)
        elif ev.type() == QEvent.Type.Enter and obj in self.tiles:
            self.hovered.emit(obj)
        elif ev.type() == QEvent.Type.Leave and obj in self.tiles:
            self.unhovered.emit(obj)
        return False

    def _reveal(self, tile):
        vw, v, margin = self.scroll.viewport().width(), self.bar.value(), SP['6']
        x0, x1 = tile.x(), tile.x() + tile.width()
        if x0 < v + margin:
            self.scroll_to(max(0, x0 - margin))
        elif x1 > v + vw - margin:
            self.scroll_to(min(self.bar.maximum(), x1 - vw + margin))


class CategoryStrip(ShelfRow):
    """A Browse group shown as cards, not rows (w-115): Genres as collage
    posters, Studios as wordmark cards. One sideways row of CategoryCards
    under the group's kicker; a card opens its category, X / Menu its row
    menu. Cards are kept by key across refreshes."""
    opened = pyqtSignal(str)
    card_menu = pyqtSignal(str, QPoint)

    def __init__(self, gkey: str, variant: str):
        w, h = CategoryCard.SIZES[variant]
        super().__init__(gkey, scaled(w), kind=variant, tile_h=scaled(h) - TILE_LIFT)
        self.gkey, self.variant = gkey, variant
        self.scale = LOOK['scale']                  # cards sized for it: a new Size, a new strip
        self.key = f'strip:{gkey}'                 # KeepPlace tells rows apart by key
        self.head.hide()
        self.row.setAlignment(Qt.AlignmentFlag.AlignBottom)

    def set_cats(self, cats, role: str, tag_of=None):
        """The cards, in order: kept ones re-pointed, new ones made, the
        rest dropped. The same keys in the same order touch no layout."""
        tag_of = tag_of or (lambda _c: '')
        old = {c.key: c for c in self.cards}
        same = [c.key for c in self.cards] == [c.key for c in cats]
        out = []
        for c in cats:
            card = old.pop(c.key, None)
            if card is None:
                card = CategoryCard(self.variant, c, role, tag_of(c))
                card.installEventFilter(self)
                card.opened.connect(self.opened)
                card.menu_asked.connect(self.card_menu)
            else:
                card.set_category(c, role, tag_of(c))
            out.append(card)
        self.cards = out
        if not same:
            while self.row.count():
                self.row.takeAt(0)
            for card in out:
                self.row.addWidget(card, 0, Qt.AlignmentFlag.AlignBottom)
            self.row.addStretch()
        for card in old.values():
            card.hide()
            card.deleteLater()

    def card(self, key: str) -> 'CategoryCard | None':
        return next((c for c in self.cards if c.key == key), None)


class CategoryRow(QWidget):
    """One strip of category cards under its kicker, for the foot of another
    view (w-269, the Library's first view). `opened(key)`, `card_menu(key,
    where)`, `show_all()`."""
    opened = pyqtSignal(str)
    card_menu = pyqtSignal(str, QPoint)
    show_all = pyqtSignal()

    def __init__(self, title: str = "Categories"):
        super().__init__()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(SP['5'], SP['4'], SP['5'], SP['6'])
        lay.setSpacing(SP['2'])
        self.kicker = BrowseKicker('categories', title)
        self.kicker.hub.connect(lambda _k: self.show_all.emit())
        lay.addWidget(self.kicker)
        self.strip: CategoryStrip | None = None

    def set_cats(self, cats, total: int):
        """`cats` as cards; "All `total` ›" in the kicker."""
        old = self.strip
        if old is None or old.scale != LOOK['scale']:
            self.strip = CategoryStrip('categories', 'poster')
            self.strip.opened.connect(self.opened)
            self.strip.card_menu.connect(self.card_menu)
            self.layout().addWidget(self.strip)
            if old is not None:
                old.hide()
                old.deleteLater()
        self.kicker.set_count(total, len(cats))
        self.kicker.set_look('accent')
        self.strip.set_cats(cats, 'accent')


# Browse's groups (w-115): the colour of each kicker's disc and spines, and
# the line under its title. Yours takes its first row's colour.
GROUP_ROLE = {'for_you': 'col_mint', 'eras': 'accent', 'genres': 'col_sky',
              'studios': 'col_gold', 'stores': 'subtext'}
GROUP_REASON = {'for_you': "Shelves Nexus builds from how you play",
                'yours': "Favourites, collections and shelves you made",
                'eras': "Your games by the decade they came out",
                'genres': "From store genres, every one with a game",
                'studios': "Who made your games, from store data",
                'stores': "Where each game lives"}
STRIP_GROUPS = {'eras': 'poster', 'genres': 'poster', 'studios': 'wordmark'}


class BrowseKicker(QWidget):
    """A group's kicker on Browse (w-115): an icon disc in the group's
    colour, the title, a one-line reason, and "All N ›" (the hub, at that
    group) on For you when it has more than it shows, Genres and Studios."""
    hub = pyqtSignal(str)
    new_shelf = pyqtSignal()                 # Yours' New shelf (w-117)

    LINKS = ('for_you', 'genres', 'studios', 'categories')

    def __init__(self, gkey: str, title: str):
        super().__init__()
        self.gkey = gkey
        self.role: tuple = ()
        self.setObjectName("BrowseKicker")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(SP['3'])
        self.disc = QFrame()
        self.disc.setObjectName("KickerDisc")
        self.disc.setFixedSize(34, 34)
        dl = QHBoxLayout(self.disc)
        dl.setContentsMargins(0, 0, 0, 0)
        self.glyph = icon_label(categories.GROUP_GLYPH.get(gkey, G['shelves']), 18,
                                P['subtext'])
        dl.addWidget(self.glyph, 0, Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(self.disc, 0, Qt.AlignmentFlag.AlignVCenter)
        col = QVBoxLayout()
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(0)
        self.text = label(title, "KickerTitle")
        col.addWidget(self.text)
        self.reason = label(GROUP_REASON.get(gkey, ''), "Muted")
        col.addWidget(self.reason)
        lay.addLayout(col)
        self.reason.setVisible(bool(self.reason.text()))   # in a layout first: no window
        lay.addStretch(1)
        self.btn_all = None
        if gkey in self.LINKS:
            b = self.btn_all = QPushButton("")
            b.setObjectName("Ghost")
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setToolTip("Every one, in All categories")
            b.clicked.connect(lambda: self.hub.emit(self.gkey))
            lay.addWidget(b, 0, Qt.AlignmentFlag.AlignVCenter)
        self.btn_new = None
        if gkey == 'yours':
            b = self.btn_new = QPushButton("New shelf")
            b.setObjectName("Ghost")
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setToolTip("Make your own shelf from rules")
            set_glyph_icon(b, G['plus'], 14, 'subtext', hover_role='text')
            b.clicked.connect(self.new_shelf)
            b.hide()
            lay.addWidget(b, 0, Qt.AlignmentFlag.AlignVCenter)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        self.set_look(GROUP_ROLE.get(gkey, 'accent'))

    def set_look(self, role: str):
        """The disc in `role` (a colour role): a soft wash, the glyph solid."""
        role = role if role in P else 'accent'
        if (role, P[role]) == self.role:                # a theme change recolours it
            return
        self.role = (role, P[role])
        c = QColor(P[role])
        self.disc.setStyleSheet(f"QFrame#KickerDisc {{ background: rgba({c.red()}, {c.green()}, "
                                f"{c.blue()}, 36); border-radius: {R['control']}px; }}")
        set_icon_label(self.glyph, self.glyph.text(), 18, role)

    def set_count(self, total: int, shown: int):
        """"All N ›": shown on Genres and Studios, and on For you only when
        the hub has rows Browse leaves out."""
        b = self.btn_all
        if b is None:
            return
        b.setText(f"All {total} ›")
        b.setVisible(self.gkey != 'for_you' or total > shown)

    def set_can_add(self, on: bool):
        if self.btn_new is not None:
            self.btn_new.setVisible(on)


class BrowseHead(QWidget):
    """The top of Browse: a jump chip per group (scrolls there), then on
    the right All categories (the hub), "N hidden" (bring a row back) and
    New shelf; under them a muted note while the facts index is filling."""
    jump = pyqtSignal(str)
    hub = pyqtSignal()
    hidden_menu = pyqtSignal(QPoint)
    new_shelf = pyqtSignal()

    def __init__(self):
        super().__init__()
        self.setObjectName("BrowseHead")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(SP['2'])
        self.bar = WrapRow(SP['2'])
        self.bar.left.setSpacing(SP['1_5'])
        self._chips: dict[str, QPushButton] = {}
        self._chip_sig = None
        self.bar.left.addStretch(1)
        right = QWidget()
        rl = QHBoxLayout(right)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.setSpacing(SP['1'])
        self.btn_hub = self._ghost("All categories", G['grid'], "Every category, as tiles")
        self.btn_hub.clicked.connect(self.hub)
        self.btn_hidden = self._ghost("", None, "Bring back a row you hid")
        self.btn_hidden.clicked.connect(lambda: self.hidden_menu.emit(
            self.btn_hidden.mapToGlobal(QPoint(0, self.btn_hidden.height()))))
        self.btn_new = self._ghost("New shelf", G['plus'], "Make your own shelf from rules")
        self.btn_new.clicked.connect(self.new_shelf)
        for b in (self.btn_hub, self.btn_hidden, self.btn_new):
            rl.addWidget(b)
        lay.addWidget(self.bar)
        # w-117: the jump chips are gone and the bar's buttons moved (All
        # categories is a tab, N hidden and New shelf are in the Library's
        # ⋮ menu, New shelf also on the Yours kicker). The bar stays hidden:
        # its buttons keep the state those read.
        self.bar.hide()
        self.note = label("", "Muted", wrap=True)
        self.note.hide()
        lay.addWidget(self.note)
        self.bar.set_right(right)                 # last: its filter reads the parts above
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)

    @staticmethod
    def _ghost(text: str, glyph: str | None, tip: str) -> QPushButton:
        b = QPushButton(text)
        b.setObjectName("Ghost")
        b.setCursor(Qt.CursorShape.PointingHandCursor)
        b.setToolTip(tip)
        if glyph:
            set_glyph_icon(b, glyph, 15, 'subtext', hover_role='text')
        return b

    def set_state(self, groups: list[tuple[str, str]], note: str = '', hidden: int = 0,
                  can_add: bool = False):
        """`groups`: (key, title) of the groups Browse shows, in order."""
        sig = tuple(groups)
        if sig != self._chip_sig:
            self._chip_sig = sig
            old, self._chips = self._chips, {}
            while self.bar.left.count():
                self.bar.left.takeAt(0)
            for gkey, title in groups:
                b = old.pop(gkey, None)
                if b is None:
                    b = QPushButton(title)
                    b.setObjectName("Chip")
                    b.setCursor(Qt.CursorShape.PointingHandCursor)
                    b.setFocusPolicy(Qt.FocusPolicy.TabFocus)
                    b.setToolTip(f"Jump to {title}")
                    set_glyph_icon(b, categories.GROUP_GLYPH.get(gkey, G['grid']), 14,
                                   'subtext', hover_role='text')
                    b.clicked.connect(lambda _=False, k=gkey: self.jump.emit(k))
                self.bar.left.addWidget(b)
                self._chips[gkey] = b
            self.bar.left.addStretch(1)
            for b in old.values():
                b.hide()
                b.deleteLater()
        self.btn_hub.setVisible(bool(groups))
        self.btn_hidden.setText(f"{hidden} hidden")
        self.btn_hidden.setVisible(hidden > 0)
        self.btn_new.setVisible(can_add)
        self.note.setText(note)
        self.note.setVisible(bool(note))

    def chips(self) -> dict[str, QPushButton]:
        return dict(self._chips)


# Siblings, imported last: they import this module too, and every use
# below is inside a function, so the cycle resolves at call time.
from .art import anim_ms  # noqa: E402
from .tiles import CategoryCard, GameTile, SpineCard  # noqa: E402
from .widgets import (icon_button, icon_label, label, set_glyph_icon, set_icon_label,  # noqa: E402
    WrapRow)
