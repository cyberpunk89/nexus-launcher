"""What every Home widget is built from: the card (DashWidget), a row you can
click, a glyph badge, and Home's spacing."""

from PyQt6.QtCore import pyqtSignal, QRectF, Qt, QUrl
from PyQt6.QtGui import (QBrush, QColor, QDesktopServices, QFont, QLinearGradient, QPainter,
    QPainterPath, QRadialGradient)
from PyQt6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QVBoxLayout,
    QWidget)

from nexus.social import steam_appid

from .widget_spec import SPEC
from .theme import FONTS, FS, G, GRAD, P, R, SP
from .home_layout import DASH_SIZES


# Home's spacing (Customise → Density, w-90): Home only, on top of Appearance →
# Size. Comfortable is how Home always looked.
DASH_DENSITY = {
    'comfortable': {'grid_h': SP['4'], 'grid_v': SP['5'], 'card_pad': SP['4'],
                    'art_side': int(SP['8'] * 1.5), 'art_tb': SP['5'], 'row_gap': SP['3'],
                    'clean_gap': SP['4'], 'home_side': SP['5'], 'home_top': SP['4']},
    'compact': {'grid_h': SP['3'], 'grid_v': SP['3'], 'card_pad': SP['3'],
                'art_side': SP['8'], 'art_tb': SP['4'], 'row_gap': SP['2'],
                'clean_gap': SP['3'], 'home_side': SP['4'], 'home_top': SP['3']},
}
DENSITY_LABELS = {'comfortable': "Comfortable", 'compact': "Compact"}


class ClickRow(QFrame):
    """A focusable, clickable row with a real layout (a QPushButton ignores
    its child layout's height, so wrapped text in it collapses)."""
    clicked = pyqtSignal()

    def __init__(self):
        super().__init__()
        self.setObjectName("DashRow")
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def mouseReleaseEvent(self, ev):
        if ev.button() == Qt.MouseButton.LeftButton and self.rect().contains(ev.position().toPoint()):
            self.clicked.emit()
        super().mouseReleaseEvent(ev)

    def keyPressEvent(self, ev):
        if ev.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            self.clicked.emit()
        else:
            super().keyPressEvent(ev)


class GlyphBadge(QWidget):
    """A widget's icon on a small gradient tile; round_ makes it a disc, for
    a capsule (For you now's pill) whose corners it must follow."""

    def __init__(self, glyph: str, grad: str, size: int = 28, round_: bool = False):
        super().__init__()
        self.glyph, self.grad, self.round = glyph, grad, round_
        self.setFixedSize(size, size)

    def paintEvent(self, ev):
        pt = QPainter(self)
        pt.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect())
        g = QLinearGradient(r.topLeft(), r.bottomRight())
        a, b = (QColor(c) for c in GRAD[self.grad])
        g.setColorAt(0.0, a)
        g.setColorAt(1.0, b)
        pt.setPen(Qt.PenStyle.NoPen)
        pt.setBrush(QBrush(g))
        rad = r.height() / 2 if self.round else min(float(R['control']), r.height() / 2)
        pt.drawRoundedRect(r, rad, rad)
        f = QFont(FONTS.icon)
        f.setPixelSize(int(self.height() * 0.5))
        pt.setFont(f)
        pt.setPen(QColor(P['on_accent']))
        pt.drawText(r, Qt.AlignmentFlag.AlignCenter, self.glyph)
        pt.end()


SIZE_LABELS = {'small': "Small", 'tall': "Tall", 'wide': "Wide", 'full': "Full width",
               'cinematic': "Cinematic", 'banner': "Banner"}


class DashWidget(QFrame):
    """One dashboard card. Subclasses set the class attributes and fill
    `self.body` in fill(hub); `hub` is the main window (games, jobs, pages).
    Shelf widgets are unframed rows of tiles instead of cards."""
    KIND, TITLE, GLYPH, GRAD, LINK = '', '', '', 'dusk', None
    TITLES: dict = {}                     # a title of its own at some sizes (Friends at Small)
    FRAMED = True
    HEAD = True                           # a framed card's badge and title row
    go = pyqtSignal(str)                  # open a page
    edit = pyqtSignal(str, str)           # (kind, action) from the edit bar
    pressed = pyqtSignal(str)             # clicked in Customise: this card is the selected one (w-159)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("DashCard" if self.FRAMED else "DashShelf")
        self.size_ = 'small'
        self.options: dict = {}           # its DASH_OPTIONS, set with the size by refresh
        self.more = None                  # a growing card's GrowHost (w-155)
        self.selected = False             # Customise: the card whose bar shows (w-159)
        self.editing = False
        self.shelf_label: str | None = None
        lay = QVBoxLayout(self)
        pad = SP['4'] if self.FRAMED else 0
        lay.setContentsMargins(pad, pad - 2 if pad else 0, pad, pad)
        lay.setSpacing(SP['2_5'])
        self.editbar = self._edit_bar()
        self.editbar.setVisible(False)
        lay.addWidget(self.editbar)
        self.title_label: QLabel | None = None
        self.head_lay: QHBoxLayout | None = None
        if self.FRAMED and self.HEAD:
            head = self.head_lay = QHBoxLayout()
            head.setSpacing(SP['2'])
            head.addWidget(GlyphBadge(self.GLYPH, self.GRAD))
            t = self.title_label = label(self.TITLE, "DashTitle")
            head.addWidget(t)
            head.addStretch()
            if self.LINK:
                more = self.open_btn = QPushButton("Open")
                more.setObjectName("Ghost")
                more.setCursor(Qt.CursorShape.PointingHandCursor)
                more.clicked.connect(lambda: self.go.emit(self.LINK))
                head.addWidget(more)
            lay.addLayout(head)
        self.body = QVBoxLayout()
        self.body.setSpacing(SP['1_5'])
        lay.addLayout(self.body)
        if self.FRAMED:
            lay.addStretch()

    def show_head(self, on: bool):
        """The badge, title and Open of a framed card (a quiet card has none)."""
        for i in range(self.head_lay.count() if self.head_lay is not None else 0):
            w = self.head_lay.itemAt(i).widget()
            if w is not None:
                w.setVisible(on)

    def _edit_bar(self):
        bar = QFrame()
        bar.setObjectName("DashEditBar")
        bl = QHBoxLayout(bar)
        bl.setContentsMargins(SP['2'], SP['1'], SP['1'], SP['1'])
        bl.setSpacing(SP['0_5'])                 # tight: three cards fit beside the panel (w-157)
        self.edit_name = label(self.TITLE, "StatLabel")
        # The name is there for room it finds: it never sets the card's least
        # width (the panel docked at Home's right leaves cards ~340 px, w-157).
        self.edit_name.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        bl.addWidget(self.edit_name, 1)
        for glyph, act, tip in ((G['arrow_left'], 'left', "Move left"), (G['arrow_up'], 'up', "Move up"),
                                (G['arrow_down'], 'down', "Move down"),
                                (G['arrow_right'], 'right', "Move right")):
            b = icon_button(glyph, tip, 28, "Ghost", round_=True)
            b.clicked.connect(lambda _=False, a=act: self.edit.emit(self.KIND, a))
            bl.addWidget(b)
        self.btn_size = QPushButton()             # cycles the sizes its spec allows
        self.btn_size.setObjectName("Ghost")
        self.btn_size.setToolTip("Change size")
        self.btn_size.clicked.connect(lambda: self.edit.emit(self.KIND, 'size'))
        bl.addWidget(self.btn_size)
        # More opens the Style, Size and Hide menu (a popover, Dashboard.more_menu).
        self.btn_more = QPushButton("More")
        self.btn_more.setObjectName("Ghost")
        self.btn_more.setToolTip("Style, size and hide")
        set_glyph_icon(self.btn_more, G['chevron_down'], 14)
        self.btn_more.clicked.connect(lambda: self.edit.emit(self.KIND, 'more'))
        bl.addWidget(self.btn_more)
        return bar

    def set_editing(self, on: bool, size: str, shelf: str | None = None):
        self.size_ = size
        self.editing = on
        self.editbar.setVisible(on and self.selected)
        title = self.title_for(size)
        self.edit_name.setText(title)
        if self.title_label is not None:
            self.title_label.setText(title)
        self.shelf_label = shelf
        sizes = DASH_SIZES.get(self.KIND, ('small',))
        self.btn_size.setVisible(len(sizes) > 1)
        self.btn_size.setText(SIZE_LABELS[size])
        self.setProperty('editing', on)
        self.setProperty('selected', on and self.selected)
        self.style().unpolish(self)
        self.style().polish(self)

    def title_for(self, size: str) -> str:
        return self.TITLES.get(size, self.TITLE)

    def mousePressEvent(self, ev):
        if self.editing:
            self.pressed.emit(self.KIND)
        super().mousePressEvent(ev)

    def set_density(self, d: dict):
        """Home's density (DASH_DENSITY): a card's padding."""
        if self.FRAMED:
            pad = d['card_pad']
            self.layout().setContentsMargins(pad, pad - 2, pad, pad)

    def bind(self, hub):
        """Wire to the window once, when the dashboard is built (the Stage
        hooks into Home's view); most widgets need nothing."""

    def has_content(self, hub) -> bool:
        """Shelf widgets with nothing to show stay out of the layout."""
        return True

    def fill(self, hub):
        pass

    def why(self, hub) -> str:
        """Why the Customise gallery recommends this widget (w-158), from
        data already in hand (never an ask): '' when there is no reason."""
        return ''

    def needs_note(self, hub) -> str:
        """What the Customise gallery says instead of the note while this card
        cannot show (w-163: "Needs Steam or Game-db · Open Settings"); '' when nothing is
        missing."""
        return ''

    def preview_seed(self, hub):
        """The Customise gallery's preview (w-158): before fill, put in what
        fill would otherwise ask the CLI for, from `hub.sample`. Most widgets
        read only the hub and need nothing."""

    def clear(self):
        clear_layout(self.body)
        self.more = None
        self.layout().setStretchFactor(self.body, 0)

    @property
    def grows(self) -> bool:
        """Shows more rows when the grid gives it more height (w-155)."""
        spec = SPEC[self.KIND]
        return spec.grows and (not spec.grow_sizes or self.size_ in spec.grow_sizes)

    def add_more(self, pool, build, cols: int = 1, col_gap: int = 0, on_count=None):
        """After the base rows: the rest of `pool` (built by `build(item)`)
        as far as the card's given height lets whole rows show. A GrowHost
        has no size of its own, so this never changes the card's natural
        height (the grid would measure, grow and loop)."""
        if not (self.grows and pool):
            return None
        host = self.more = GrowHost(pool, build, cols, self.body.spacing(), col_gap, on_count)
        self.body.addWidget(host, 1)
        self.layout().setStretchFactor(self.body, 1)       # the body takes the spare height
        return host

    def _error(self, message: str, retry) -> bool:
        """A failed load: say why, with Retry (instead of "Loading…" that
        never ends). False when there's no error to show."""
        if not message:
            return False
        self.body.addWidget(label(f"Couldn't load — {message}", "Muted", wrap=True))
        b = QPushButton("Retry")
        b.clicked.connect(retry)
        self.body.addWidget(b, 0, Qt.AlignmentFlag.AlignLeft)
        return True

    # small row helpers shared by the card widgets
    def row(self, glyph: str, text: str, sub: str = '', color: str | None = None,
            on_click=None) -> QWidget:
        w = ClickRow() if on_click else QWidget()
        if on_click:
            w.clicked.connect(on_click)
        lay = QHBoxLayout(w)
        lay.setContentsMargins(SP['1'], SP['1'], SP['1'], SP['1'])
        lay.setSpacing(SP['2'])
        ic = icon_label(glyph, 13, color or P['muted'])
        ic.setFixedWidth(18)
        lay.addWidget(ic, 0, Qt.AlignmentFlag.AlignTop)
        col = QVBoxLayout()
        col.setSpacing(0)
        t = label(text, None, wrap=True)
        t.setStyleSheet(f"color: {P['text']}; font-size: {FS['xs']}px;")
        t.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        col.addWidget(t)
        if sub:
            sl = label(sub, "Muted", wrap=True)
            sl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
            col.addWidget(sl)
        lay.addLayout(col, 1)
        return w

    def paintEvent(self, ev):
        super().paintEvent(ev)
        if not self.FRAMED:
            return
        # A soft glow of the widget's gradient in its top-left corner.
        pt = QPainter(self)
        pt.setRenderHint(QPainter.RenderHint.Antialiasing)
        clip = QPainterPath()
        clip.addRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), R['card'], R['card'])
        pt.setClipPath(clip)
        g = QRadialGradient(0.0, 0.0, float(max(160, self.width() * 0.6)))
        c = QColor(GRAD[self.GRAD][0]); c.setAlphaF(0.10)
        e = QColor(c); e.setAlphaF(0.0)
        g.setColorAt(0.0, c)
        g.setColorAt(1.0, e)
        pt.fillRect(self.rect(), QBrush(g))
        pt.end()


def _visible_games(hub):
    """What Home and its widgets are about: installed, not hidden, and one
    copy of a game you have in several stores."""
    return [g for g in hub._games if not g.get('hidden') and is_installed(g)
            and not g.get('dup_of')]


_game_store_id = steam_appid             # details and friends import it from here


def game_row(g: dict, right: list, on_click, sub: str = '') -> ClickRow:
    """A dashboard row for a store game: header thumbnail (fetched once,
    cached), title (and an optional muted line), then `right` widgets."""
    w = ClickRow()
    w.clicked.connect(on_click)
    lay = QHBoxLayout(w)
    lay.setContentsMargins(SP['1'], SP['1'], SP['1'], SP['1'])
    lay.setSpacing(SP['2_5'])
    thumb = DealArt(64, 30, R['sm'])
    thumb.round_all = True
    thumb.set_url(g.get('headerImage'))
    lay.addWidget(thumb)
    col = QVBoxLayout()
    col.setSpacing(0)
    t = plain_label(g.get('title') or '', None)
    t.setStyleSheet(f"color: {P['text']}; font-size: {FS['xs']}px;")
    t.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
    col.addWidget(t)
    parts = [thumb, t]
    w.sub_label = None
    if sub:
        sl = w.sub_label = label(sub, "Muted")
        sl.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        col.addWidget(sl)
        parts.append(sl)
    lay.addLayout(col, 1)
    for x in right:
        lay.addWidget(x)
        parts.append(x)
    for x in parts:
        x.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
    return w


def open_url(url: str):
    """The browser (a function of its own, so tests can stand in for it)."""
    QDesktopServices.openUrl(QUrl(url))


# Siblings, imported last: they import this module too, and every use
# below is inside a function, so the cycle resolves at call time.
from .deals import DealArt  # noqa: E402
from .gameinfo import is_installed  # noqa: E402
from .widgets import (clear_layout, GrowHost, icon_button, icon_label, label,  # noqa: E402
    plain_label, set_glyph_icon)  # noqa: E402
