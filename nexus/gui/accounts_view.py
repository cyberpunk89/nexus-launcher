"""Settings > Accounts and keys (w-237), the widgets: a card per account on
the hub (tile, name, chip, one line, an optional button, Details ›), the
hub's two shelves of cards, and an account's sub-page header (crumb, tile,
name, chip, what it is for, a few facts). What they say comes from
accounts.py; the rows under a sub-page are the category's own groups.

Everything is built into a parented layout before it is shown
(test_no_transient_windows), and every slot is a bound method."""

from PyQt6.QtCore import pyqtSignal, QPointF, Qt
from PyQt6.QtGui import QPainter, QPixmap
from PyQt6.QtWidgets import (QFrame, QGridLayout, QHBoxLayout, QLabel, QPushButton,
    QVBoxLayout, QWidget)

from .accounts import ACCOUNTS, Account, AccountStatus, SHELVES
from .common import STORE_LOGO_DIR
from .details import ElideLabel
from .theme import G, P, SP, mono
from .widgets import (clear_layout, crumb_row, glyph_pixmap, icon_label, label,
    set_glyph_icon, svg_pixmap)

CARD_MIN_H = 132
TILE, TILE_BIG = 40, 56


def _repolish(w: QWidget):
    w.style().unpolish(w)
    w.style().polish(w)


class AccountTile(QLabel):
    """The square beside an account's name: its logo (a store SVG from
    assets/stores, else its icon-font glyph) in plain white on a dark theme
    and black on a light one (theme.mono), checked at paint time so it follows
    theme changes; the short word when it has none."""

    LOGO = 0.55                                 # the logo's share of the tile

    def __init__(self, acct: Account, size: int):
        super().__init__("")
        self.setObjectName("AccountTile")
        self.setFixedSize(size, size)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._logo = acct.logo
        self._svg = STORE_LOGO_DIR / f"{acct.logo}.svg" if acct.logo else None
        self.setAccessibleName(acct.name)
        self._cache: tuple | None = None            # ((accent, px, dpr), pixmap)
        if not self._pixmap():
            self.setText(acct.tile)

    def _pixmap(self) -> QPixmap | None:
        """The logo, rendered once per (accent, size, dpr)."""
        if not self._logo:
            return None
        px = int(self.width() * self.LOGO)
        dpr = self.devicePixelRatioF() or 2.0
        key = (mono(), px, dpr)
        if self._cache is None or self._cache[0] != key:
            self._cache = (key, self._render(px, dpr))
        return self._cache[1]

    def _render(self, px: int, dpr: float) -> QPixmap | None:
        if self._svg is not None and self._svg.exists():
            pm = svg_pixmap(self._svg, mono(), px, dpr)
            if pm is not None:
                return pm
        glyph = G.get(self._logo)
        return glyph_pixmap(glyph, mono(), px, dpr) if glyph else None

    def paintEvent(self, e):
        super().paintEvent(e)                   # the QSS box (and the word, if any)
        pm = None if self.text() else self._pixmap()
        if pm is None:
            return
        w = pm.width() / pm.devicePixelRatio()
        h = pm.height() / pm.devicePixelRatio()
        pt = QPainter(self)
        pt.drawPixmap(QPointF((self.width() - w) / 2, (self.height() - h) / 2), pm)
        pt.end()


def _chip() -> QLabel:
    c = label("", "OvPill")
    c.setAlignment(Qt.AlignmentFlag.AlignCenter)
    return c


def _set_chip(chip: QLabel, st: AccountStatus):
    if chip.text() != st.chip:
        chip.setText(st.chip)
    if chip.property('state') != st.pill:           # repolish only on a real change
        chip.setProperty('state', st.pill)
        _repolish(chip)


class AccountCard(QFrame):
    """One account on the hub. Its button runs the card's verb (Sync now,
    Refresh now) or opens the sub-page at the row that sees to it."""
    details = pyqtSignal(str)               # account key
    action = pyqtSignal(str, str)           # (account key, verb)

    def __init__(self, acct: Account):
        super().__init__()
        self.acct = acct
        self.status: AccountStatus | None = None
        self.setObjectName("Card")
        self.setMinimumHeight(CARD_MIN_H)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(SP['4'], SP['4'], SP['4'], SP['4'])
        lay.setSpacing(SP['3'])
        top = QHBoxLayout()
        top.setSpacing(SP['3'])
        top.addWidget(AccountTile(acct, TILE), 0, Qt.AlignmentFlag.AlignVCenter)
        self.name = label(acct.name, "AccountName")
        top.addWidget(self.name, 1)
        self.chip = _chip()
        top.addWidget(self.chip, 0, Qt.AlignmentFlag.AlignVCenter)
        lay.addLayout(top)
        self.line = ElideLabel("", "Muted")
        lay.addWidget(self.line, 1, Qt.AlignmentFlag.AlignTop)
        foot = QHBoxLayout()
        foot.setSpacing(SP['2'])
        self.btn = QPushButton()
        self.btn.clicked.connect(self._act)
        foot.addWidget(self.btn)
        foot.addStretch(1)
        self.more = QPushButton("Details")
        self.more.setObjectName("Ghost")
        self.more.setAccessibleName(f"{acct.name} details")
        self.more.setLayoutDirection(Qt.LayoutDirection.RightToLeft)     # chevron after
        set_glyph_icon(self.more, G['chevron_right'], 14, 'muted', hover_role='text')
        self.more.clicked.connect(self._details)
        foot.addWidget(self.more)
        lay.addLayout(foot)
        self.btn.hide()

    def set_status(self, st: AccountStatus):
        self.status = st
        _set_chip(self.chip, st)
        self.line.setText(st.line)
        self.line.setToolTip(st.line)
        self.btn.setText(st.action or "")
        self.btn.setVisible(bool(st.action))
        warn = 'warning' if st.state == 'needs' else ''
        if self.property('state') != warn:
            self.setProperty('state', warn)
            _repolish(self)

    def _act(self):
        st = self.status
        if st is not None:
            self.action.emit(self.acct.key, st.verb)

    def _details(self):
        self.details.emit(self.acct.key)


class AccountsHub(QWidget):
    """The Accounts page without a search: Stores, then Services and keys,
    each a grid of cards (two columns, one in a narrow window)."""
    details = pyqtSignal(str)
    action = pyqtSignal(str, str)

    def __init__(self):
        super().__init__()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(SP['6'])
        self.cards: dict[str, AccountCard] = {}
        self.grids: dict[str, QGridLayout] = {}
        for shelf, title, glyph in SHELVES:
            box = QVBoxLayout()
            box.setSpacing(SP['2'])
            head = QHBoxLayout()
            head.setSpacing(SP['2'])
            head.addWidget(icon_label(G[glyph], 17, P['accent']))
            head.addWidget(label(title, "ShelfTitle"))
            head.addStretch()
            box.addLayout(head)
            grid = QGridLayout()
            grid.setContentsMargins(0, 0, 0, 0)
            grid.setHorizontalSpacing(SP['3'])
            grid.setVerticalSpacing(SP['3'])
            box.addLayout(grid)
            lay.addLayout(box)
            self.grids[shelf] = grid
            for acct in ACCOUNTS:
                if acct.shelf != shelf:
                    continue
                card = AccountCard(acct)
                card.details.connect(self.details)
                card.action.connect(self.action)
                self.cards[acct.key] = card
        self.set_columns(2)

    def set_columns(self, n: int):
        for shelf, grid in self.grids.items():
            keys = [a.key for a in ACCOUNTS if a.shelf == shelf]
            for i, key in enumerate(keys):
                grid.removeWidget(self.cards[key])
                grid.addWidget(self.cards[key], i // n, i % n)
            for c in range(2):
                grid.setColumnStretch(c, 1 if c < n else 0)

    def set_statuses(self, sts: dict):
        for key, st in sts.items():
            if key in self.cards:
                self.cards[key].set_status(st)


class AccountHeader(QWidget):
    """An account's sub-page head: the crumb back to the hub, then a card
    with its tile, name, chip, what it is for and its facts."""
    back = pyqtSignal()

    def __init__(self):
        super().__init__()
        self.acct: Account | None = None
        self._fact_labels: list[tuple[QLabel, QLabel]] = []
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(SP['6'])
        crumbs, self.crumb, self.crumb_tail = crumb_row(
            "Accounts and keys", "Back to Settings › Accounts and keys", self.back,
            G['chevron_left'])
        outer.addLayout(crumbs)
        card = QFrame()
        card.setObjectName("Card")
        v = QVBoxLayout(card)
        v.setContentsMargins(SP['5'], SP['5'], SP['5'], SP['5'])
        v.setSpacing(SP['3'])
        top = QHBoxLayout()
        top.setSpacing(SP['4'])
        self.tile_box = QHBoxLayout()
        self.tile_box.setContentsMargins(0, 0, 0, 0)
        top.addLayout(self.tile_box)
        texts = QVBoxLayout()
        texts.setSpacing(SP['1'])
        line = QHBoxLayout()
        line.setSpacing(SP['2'])
        self.title = label("", "AccountTitle")
        line.addWidget(self.title)
        self.chip = _chip()
        line.addWidget(self.chip, 0, Qt.AlignmentFlag.AlignVCenter)
        line.addStretch(1)
        texts.addLayout(line)
        self.desc = label("", "Muted", wrap=True)
        texts.addWidget(self.desc)
        top.addLayout(texts, 1)
        v.addLayout(top)
        self.facts = QHBoxLayout()
        self.facts.setContentsMargins(TILE_BIG + SP['4'], 0, 0, 0)
        self.facts.setSpacing(SP['6'])
        self.facts_host = QWidget()
        self.facts_host.setLayout(self.facts)
        v.addWidget(self.facts_host)
        outer.addWidget(card)

    def load(self, acct: Account, st: AccountStatus | None, desc: str):
        if self.acct is not acct:
            self.acct = acct
            clear_layout(self.tile_box)
            self.tile_box.addWidget(AccountTile(acct, TILE_BIG), 0, Qt.AlignmentFlag.AlignTop)
            self.title.setText(acct.name)
            self.crumb_tail.setText(f" › {acct.name}")
        self.desc.setText(desc)
        self.desc.setVisible(bool(desc))
        if st is not None:
            self.set_status(st)

    def set_status(self, st: AccountStatus):
        _set_chip(self.chip, st)
        if len(self._fact_labels) != len(st.facts):     # rebuilt only when the count changes
            clear_layout(self.facts)
            self._fact_labels = []
            for _ in st.facts:
                col = QVBoxLayout()
                col.setSpacing(SP['0_5'])
                pair = (label("", "AccountFact"), label("", "AccountFactLabel"))
                col.addWidget(pair[0])
                col.addWidget(pair[1])
                self.facts.addLayout(col)
                self._fact_labels.append(pair)
            self.facts.addStretch(1)
        for (val, wh), (value, what) in zip(self._fact_labels, st.facts):
            if val.text() != value:
                val.setText(value)
            if wh.text() != what:
                wh.setText(what)
        self.facts_host.setVisible(bool(st.facts))
