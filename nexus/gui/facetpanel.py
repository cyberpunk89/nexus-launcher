"""The Filter panel (w-267): every value your games have as a chip with a live
count, in the groups of nexus/facets.py. It draws a facets.panel() payload and
says which chip was pressed; the state and the games stay with whoever shows
it (the Library's Filter popover today).

A chip that is still wanted is kept across a refresh, so focus stays on the
one you pressed. The Quick row is chosen once per opening (`reopen`) and only
its counts move after that: a row that reshuffles under the pointer is no
shortcut."""

from PyQt6.QtCore import pyqtSignal, Qt
from PyQt6.QtWidgets import (QFrame, QGridLayout, QHBoxLayout, QPushButton, QScrollArea,
    QSizePolicy, QVBoxLayout, QWidget)

from .theme import G, scaled, SP
from .widgets import amp, FlowLayout, icon_button, label

QUICK = 'quick'
TWO_COLUMNS = 460            # px of content from which the groups sit two abreast


def facet_chip(text: str) -> QPushButton:
    b = QPushButton()
    b.setObjectName("Chip")
    b.setCheckable(True)
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    b._text = text
    return b


class _Group(QWidget):
    """A heading over its wrapping chips."""

    def __init__(self, key: str, title: str):
        super().__init__()
        self.key = key
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(SP['1_5'])
        lay.addWidget(label(title.upper(), "SectionKicker"))
        host = QWidget()
        self.flow = FlowLayout(host, 0, SP['1_5'])
        lay.addWidget(host)
        lay.addStretch()

    def put(self, chips: list[QPushButton]):
        """These chips, in this order; untouched when they already are."""
        now = [self.flow.itemAt(i).widget() for i in range(self.flow.count())]
        if now == chips:
            return
        for c in now:
            self.flow.removeWidget(c)
        self.flow.add_widgets(chips)


class _Tall(QVBoxLayout):
    """The panel's column: as tall as its groups want at a width. A layout, as
    a widget's own heightForWidth is never asked once it has one."""

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, width):
        return self.parentWidget().height_at(width)


class FacetPanel(QWidget):
    toggled = pyqtSignal(str, str)               # group, value
    reset = pyqtSignal()
    save_asked = pyqtSignal()                    # keep this filter as a shelf
    close_asked = pyqtSignal()
    MORE_AT = 6                                  # genres shown before "More"

    def __init__(self, make_chip=None):
        """`make_chip(group, value, text)`: a chip of your own for a value
        (a collection's, with its icon and menu), or None for the plain one."""
        super().__init__()
        self._make = make_chip or (lambda group, value, text: None)
        self._chips: dict[tuple[str, str, str], QPushButton] = {}     # (place, group, value)
        self._groups: dict[str, _Group] = {}
        self._quick: list[tuple[str, str, str]] | None = None
        self._all_genres = False
        self._payload = self._state = None
        self._columns, self._placed, self._order = 0, None, []
        lay = _Tall(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(SP['3'])
        self.head = QWidget()
        hl = QHBoxLayout(self.head)
        hl.setContentsMargins(0, 0, 0, 0)
        hl.setSpacing(SP['2'])
        hl.addWidget(label("Filter", "SmartHead"))
        self.count = label("", "Muted")
        hl.addWidget(self.count, 1)
        close = icon_button(G['close'], "Close (Esc)", 28, "Ghost", round_=True)
        close.setFocusPolicy(Qt.FocusPolicy.NoFocus)          # Esc, B and the button close it
        close.clicked.connect(self.close_asked)
        hl.addWidget(close)
        lay.addWidget(self.head)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.body = QWidget()
        self.body.setObjectName("FacetBody")
        self.grid = QGridLayout(self.body)
        self.grid.setContentsMargins(0, 0, SP['2'], 0)        # the scroll bar's lane
        self.grid.setHorizontalSpacing(SP['4'])
        self.grid.setVerticalSpacing(SP['4'])
        self.scroll.setWidget(self.body)
        lay.addWidget(self.scroll, 1)

        self.foot = QWidget()
        self.foot_row = QHBoxLayout(self.foot)
        self.foot_row.setContentsMargins(0, 0, 0, 0)
        self.foot_row.setSpacing(SP['2'])
        self.btn_reset = QPushButton("Show everything again")
        self.btn_reset.setObjectName("Ghost")
        self.btn_reset.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_reset.clicked.connect(self.reset)
        self.foot_row.addWidget(self.btn_reset)
        self.foot_row.addStretch()
        self.btn_save = QPushButton("Save as shelf…")
        self.btn_save.setObjectName("Ghost")
        self.btn_save.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_save.clicked.connect(self.save_asked)
        self.foot_row.addWidget(self.btn_save)
        lay.addWidget(self.foot)
        self.btn_more = QPushButton(self.body)
        self.btn_more.setObjectName("Ghost")
        self.btn_more.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_more.clicked.connect(self._more)
        self.btn_more.hide()
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)

    # ---- what it shows ----
    def reopen(self):
        """A fresh look: the next payload picks the Quick row again."""
        self._quick, self._all_genres = None, False
        self.scroll.verticalScrollBar().setValue(0)

    def chip(self, group: str, value: str) -> QPushButton | None:
        """The value's chip in its own group."""
        return self._chips.get((group, group, value))

    def set_save(self, why_not: str = ''):
        """Whether this filter can be kept as a shelf, or why it can't."""
        self.btn_save.setEnabled(not why_not)
        self.btn_save.setToolTip(why_not or "A shelf that fills itself with the games "
                                 "this filter finds")

    def refresh_looks(self):
        """A collection got another colour or icon."""
        for c in self._chips.values():
            if hasattr(c, 'set_look'):
                c.set_look()

    def set_payload(self, payload: dict, state: dict):
        self._payload, self._state = payload, state
        shown, total = payload['shown'], payload['total']
        self.count.setText(f"{shown} of {total}  ·  any value in a group, every group")
        self.btn_reset.setEnabled(any(state.values()))
        counts = {(g['key'], v): n for g in payload['groups'] for v, _t, n in g['values']}
        if self._quick is None:
            self._quick = [(k, v, t) for k, v, t, _n in payload['quick']]
        rows = [(QUICK, "Quick", [(k, v, t, counts.get((k, v), 0)) for k, v, t in self._quick])]
        for g in payload['groups']:
            rows.append((g['key'], g['label'], [(g['key'], v, t, n) for v, t, n in g['values']]))
        used, places, more = set(), [], False
        for place, title, values in rows:
            if not values:
                continue
            group = self._groups.get(place)
            if group is None:
                group = self._groups[place] = _Group(place, title)
            chips = []
            for key, value, text, n in self._listed(place, values):
                c = self._chip_for(place, key, value, text)
                c.setText(f"{amp(c._text)}  {n}")
                on = value in (state.get(key) or ())
                c.setChecked(on)
                if c.property('empty') != (n == 0 and not on):
                    c.setProperty('empty', n == 0 and not on)
                    c.style().unpolish(c)
                    c.style().polish(c)
                used.add((place, key, value))
                chips.append(c)
            if place == 'genre' and len(values) > self.MORE_AT:
                self.btn_more.setText("Fewer" if self._all_genres else "More ›")
                chips.append(self.btn_more)
                more = True
            group.put(chips)
            places.append(group)
        self.btn_more.setVisible(more)
        for g in self._groups.values():
            if g not in places:
                g.put([])
        for k in [k for k in self._chips if k not in used]:
            c = self._chips.pop(k)
            c.hide()
            c.deleteLater()
        self._arrange(places)

    def _listed(self, place, values):
        """All of a group's values; the genres past the first few wait
        behind More, but for a chosen one."""
        if place != 'genre' or self._all_genres:
            return values
        chosen = self._state.get('genre') or ()
        return [row for i, row in enumerate(values) if i < self.MORE_AT or row[1] in chosen]

    def _chip_for(self, place, key, value, text) -> QPushButton:
        c = self._chips.get((place, key, value))
        if c is None:
            c = (None if place == QUICK else self._make(key, value, text)) or facet_chip(text)
            c._text = text
            c.clicked.connect(lambda _=False, k=key, v=value: self.toggled.emit(k, v))
            self._chips[(place, key, value)] = c
        return c

    def _more(self):
        self._all_genres = not self._all_genres
        self.set_payload(self._payload, self._state)
        self.updateGeometry()

    # ---- layout ----
    def _arrange(self, places: list[_Group], columns: int = 0):
        """Quick across the top, then the groups two abreast (one when narrow)."""
        columns = columns or self._columns or 2
        sig = (columns, [g.key for g in places])
        if sig == self._placed:
            return
        self._placed, self._columns, self._order = sig, columns, places
        while self.grid.count():
            self.grid.takeAt(0)
        for g in self._groups.values():
            if g not in places:
                g.hide()
        row = col = 0
        for g in places:
            wide = g.key in (QUICK, 'show') or columns == 1
            if wide and col:
                row, col = row + 1, 0
            self.grid.addWidget(g, row, col, 1, columns if wide else 1)
            g.show()
            col = 0 if wide else (col + 1) % columns
            row += not col
        for i in range(2):
            self.grid.setColumnStretch(i, 1 if i < columns else 0)
        self.grid.setRowStretch(row + 1, 1)

    def _columns_at(self, width: int) -> int:
        return 2 if width >= scaled(TWO_COLUMNS) else 1

    def height_at(self, width: int) -> int:
        """The height that shows every group without scrolling."""
        places = self._order
        if places:
            self._arrange(places, self._columns_at(width))
        rest = self.head.sizeHint().height() + self.foot.sizeHint().height() + 2 * SP['3']
        return rest + self.grid.heightForWidth(width)

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        if self._order:
            self._arrange(self._order, self._columns_at(self.width()))
