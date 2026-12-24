"""Home's System widget: this PC, the queue and what needs a look."""

from PyQt6.QtCore import QSize, Qt
from PyQt6.QtGui import QColor, QFont, QFontMetrics, QPainter
from PyQt6.QtWidgets import (QGridLayout, QHBoxLayout, QLabel, QPushButton, QSizePolicy,
    QVBoxLayout, QWidget)

from .theme import FS, G, GRAD, P, SP
from .dash_base import ClickRow, DashWidget
from .home_facts import system_state


class SysTile(ClickRow):
    """One clickable status tile in the System widget: icon, value, caption."""

    def __init__(self, t: dict):
        super().__init__()
        self.setObjectName("SysTile")
        self.key = t['key']
        lay = QHBoxLayout(self)
        lay.setContentsMargins(SP['2_5'], SP['2'], SP['2_5'], SP['2'])
        lay.setSpacing(SP['2_5'])
        role = t['role']
        color = P['muted'] if role in ('muted', 'text') else P[role]
        ic = icon_label(G[t['glyph']], 18, color)
        ic.setFixedWidth(22)
        lay.addWidget(ic, 0, Qt.AlignmentFlag.AlignVCenter)
        col = QVBoxLayout()
        col.setSpacing(0)
        self.value = ElideLabel(t['value'], "StatValue")
        if role not in ('muted', 'text'):
            self.value.setStyleSheet(f"color: {P[role]};")
        col.addWidget(self.value)
        self.caption = ElideLabel(t['caption'], "StatLabel")
        col.addWidget(self.caption)
        lay.addLayout(col, 1)
        for w in (ic, self.value, self.caption):
            w.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setToolTip(f"{t['value']} — {t['caption']}")


class QuietLine(QLabel):
    """System's one line: the main text in `color`, then a muted extra after
    it; the whole ends in … when the card is narrow (the extra goes first)."""

    def __init__(self, main: str = '', more: str = '', color: str | None = None):
        super().__init__()
        self.main, self.more, self.color = main, more, color or P['text']
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.setMinimumWidth(10)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

    def _fonts(self):
        a, b = QFont(self.font()), QFont(self.font())
        a.setPixelSize(FS['sm'])
        b.setPixelSize(FS['xs'])
        return a, b

    def sizeHint(self):
        a, b = self._fonts()
        return QSize(QFontMetrics(a).horizontalAdvance(self.main), QFontMetrics(a).height())

    def minimumSizeHint(self):
        return QSize(10, self.sizeHint().height())

    def paintEvent(self, ev):
        a, b = self._fonts()
        fa, fb = QFontMetrics(a), QFontMetrics(b)
        pt = QPainter(self)
        flags = int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft)
        w = self.width()
        pt.setFont(a)
        pt.setPen(QColor(self.color))
        shown = fa.elidedText(self.main, Qt.TextElideMode.ElideRight, w)
        pt.drawText(self.rect(), flags, shown)
        left = w - fa.horizontalAdvance(self.main)
        if self.more and left > 0:
            pt.setFont(b)
            pt.setPen(QColor(P['muted']))
            x = fa.horizontalAdvance(self.main)
            pt.drawText(self.rect().adjusted(x, 0, 0, 0), flags,
                        fb.elidedText(" " + self.more, Qt.TextElideMode.ElideRight, left))
        pt.end()


class SystemWidget(DashWidget):
    """Setup at a glance (w-165). While nothing needs you: one quiet line
    ("All good · 412 GB free"; Wide adds the Proton build and checks passed),
    in the warning colour when there are only notes. When something does: a
    row for the one thing and its one action, above the four tiles (jobs,
    disk space, health, Proton), each opening its part of the System page
    (Proton: the Proton page)."""
    KIND, TITLE, GLYPH, GRAD, LINK = 'system', "System", G['system'], 'tide', 'system'

    def __init__(self, parent=None):
        super().__init__(parent)
        self.tiles: list = []
        self.quiet_row = self.action = self.line = None
        self.first_stop = None
        self._quiet = False
        self._pad = SP['4']

    def status(self, hub) -> dict:
        return system_state(hub)

    def set_density(self, d: dict):
        self._pad = d['card_pad']
        self._margins()

    def _margins(self):
        pad = self._pad
        if self._quiet:                  # one line: a slimmer card (w-165)
            self.layout().setContentsMargins(pad, min(pad, SP['3']), pad, min(pad, SP['3']))
        else:
            self.layout().setContentsMargins(pad, pad - 2, pad, pad)

    def _set_quiet(self, on: bool):
        self._quiet = on
        self.show_head(not on)
        self._margins()

    def fill(self, hub):
        st = self.status(hub)
        sig = (self.size_, repr(st['line']),
               repr([(t['value'], t['caption'], t['role']) for t in st['tiles']]),
               repr({k: v for k, v in (st['attention'] or {}).items() if k != 'job'}))
        if sig == getattr(self, '_sig', None):
            return                  # unchanged: keep the widgets (and pad focus) as they are
        self._sig = sig
        self.clear()
        self.tiles, self.quiet_row, self.action, self.line = [], None, None, None
        if st['attention'] is None:
            self._set_quiet(True)
            self.open_btn.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
            self.first_stop = self.quiet_row = self._quiet_row(st['line'], hub)
            self.body.addWidget(self.quiet_row)
            return
        self._set_quiet(False)
        att = st['attention']
        grid = QGridLayout()
        grid.setSpacing(SP['2'])
        cols = 4 if self.size_ == 'wide' else 2
        for i, t in enumerate(st['tiles']):
            tile = SysTile(t)
            tile.clicked.connect(lambda k=t['key']: hub.go(k))
            self.tiles.append(tile)
            grid.addWidget(tile, i // cols, i % cols)
        for c in range(cols):
            grid.setColumnStretch(c, 1)
        self.body.addWidget(self._one_thing(att, hub))
        self.body.addLayout(grid)
        # The action is the first stop; the head's Open only repeats the tiles.
        self.open_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.first_stop = self.action

    def _quiet_row(self, line: dict, hub) -> ClickRow:
        row = ClickRow()
        row.clicked.connect(lambda: hub.go('system'))
        lay = QHBoxLayout(row)
        lay.setContentsMargins(SP['1'], SP['1'], SP['1'], SP['1'])
        lay.setSpacing(SP['2_5'])
        role = line['role']
        ic = icon_label(G[line['glyph']], 16, P['muted'] if role == 'muted' else P[role])
        ic.setFixedWidth(20)
        lay.addWidget(ic, 0, Qt.AlignmentFlag.AlignVCenter)
        self.line = QuietLine(line['text'], line['extra'] if self.size_ == 'wide' else '',
                              P['warning'] if role == 'warning' else P['text'])
        self.line.setStyleSheet(f"color: {self.line.color};")
        lay.addWidget(self.line, 1)
        link = label("System", None)
        link.setStyleSheet(f"color: {P['subtext']}; font-size: {FS['xs']}px;")
        link.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        lay.addWidget(link, 0, Qt.AlignmentFlag.AlignVCenter)
        row.setToolTip(" \u00b7 ".join(x for x in (line['text'], line['extra']) if x))
        return row

    def _one_thing(self, att: dict, hub) -> QWidget:
        """The icon, what it is, why, and the one action (colour is on the
        icon: no side bar, cards keep one border)."""
        key, job = att['key'], att.get('job')
        if key == 'report':
            go = lambda: hub.open_report(att['crash'])
        elif att.get('action') == 'retry':
            go = lambda: hub._resubmit(job, job.argv)
        elif att.get('action') == 'install-ge':
            go = lambda: hub.protonpage._install('latest')
        elif key == 'activity':
            go = (lambda: hub._open_job(job)) if job else (lambda: hub.go('activity'))
        else:
            go = lambda: hub.go(key)
        w = QWidget()
        lay = QHBoxLayout(w)
        lay.setContentsMargins(SP['1'], 0, SP['1'], 0)
        lay.setSpacing(SP['2_5'])
        ic = icon_label(G[att['glyph']], 18, P[att['role']])
        ic.setFixedWidth(22)
        lay.addWidget(ic, 0, Qt.AlignmentFlag.AlignVCenter)
        col = QVBoxLayout()
        col.setSpacing(0)
        t = ElideLabel(att['text'])
        t.setStyleSheet(f"color: {P['text']}; font-size: {FS['sm']}px;")
        col.addWidget(t)
        if att.get('sub'):
            col.addWidget(ElideLabel(att['sub'], "StatLabel"))
        lay.addLayout(col, 1)
        self.action = QPushButton(att['label'])
        self.action.setObjectName("Primary")
        self.action.setCursor(Qt.CursorShape.PointingHandCursor)
        self.action.clicked.connect(lambda _=False: go())
        lay.addWidget(self.action, 0, Qt.AlignmentFlag.AlignVCenter)
        w.setToolTip(f"{att['text']}\n{att.get('sub') or ''}".strip())
        return w


# Siblings, imported last: they import this module too, and every use
# below is inside a function, so the cycle resolves at call time.
from .details import ElideLabel  # noqa: E402
from .widgets import icon_label, label  # noqa: E402
