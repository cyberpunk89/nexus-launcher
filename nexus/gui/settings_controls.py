"""What every Settings page is built from: the switch, a row, a group of rows and
a category, and the small helpers around them."""

from PyQt6.QtCore import (pyqtProperty, QEasingCurve, QPropertyAnimation, QRectF, Qt, QTimer,
    QVariantAnimation)
from PyQt6.QtGui import QColor, QPainter
from PyQt6.QtWidgets import (QCheckBox, QFrame, QHBoxLayout, QLayout, QPushButton, QVBoxLayout,
    QWidget)

from .theme import _mix, G, MS, P, R, SP
from . import motion
from .motion import anim_ms


FIELD_W = (200, 340)           # text fields on the right of a row: they share a narrow one
BLOCKED = {'NEXUS_NO_STATS': "NEXUS_NO_STATS", 'DO_NOT_TRACK': "DO_NOT_TRACK",
           'relay': "Send reports anonymously being off"}


class Switch(QCheckBox):
    """An on/off switch. A QCheckBox underneath (checked, toggled, setChecked
    all work as before), painted as a track and knob so a row of settings
    reads at a glance. Its row's title is its accessible name."""
    W, H = 40, 22

    def __init__(self, name: str = ''):
        super().__init__()
        self.setObjectName("Switch")
        self.setAccessibleName(name)
        self.setFixedSize(self.W, self.H)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._t = 1.0 if self.isChecked() else 0.0     # 0 off .. 1 on: what is painted
        self._user = False

    def _get_t(self) -> float:
        return self._t

    def _set_t(self, v: float):
        self._t = float(v)
        self.update()
    t = pyqtProperty(float, _get_t, _set_t)

    def nextCheckState(self):
        """A click or Space: the knob slides (w-220). setChecked never comes here."""
        self._user = True
        try:
            super().nextCheckState()
            self._follow()           # Qt calls checkStateSet non-virtually here: never our override
        finally:
            self._user = False

    def checkStateSet(self):
        super().checkStateSet()
        self._follow()

    def _follow(self):
        """Move the painted knob to the checked state: slide for a click, snap otherwise."""
        end = 1.0 if self.isChecked() else 0.0
        if self._user and self.isVisible():
            motion.tween(self, 't', end, MS['switch'])
        else:                                  # loading a setting: snap, never animate
            anim = self.findChild(QPropertyAnimation, 'motion:t')
            if anim is not None:
                anim.stop()
            self._t = end
            self.update()

    def hitButton(self, pos) -> bool:
        return self.rect().contains(pos)

    def paintEvent(self, ev):
        pt = QPainter(self)
        pt.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        on, enabled = self.isChecked(), self.isEnabled()
        off = _mix(P['overlay'], P['muted'], 0.3)
        t = self._t
        base = _mix(off, P['accent'], 0.3) if self.underMouse() and enabled and not on else off
        track = QColor(_mix(base, P['accent'], t))
        if not enabled:
            track.setAlphaF(0.35)
        pt.setPen(Qt.PenStyle.NoPen)
        pt.setBrush(track)
        pt.drawRoundedRect(r, r.height() / 2, r.height() / 2)
        d = r.height() - 6
        x0, x1 = r.left() + 3, r.right() - 3 - d
        x = x0 + (x1 - x0) * t
        knob = QColor(_mix(P['subtext'], P['on_accent'], t))
        if not enabled:
            knob.setAlphaF(0.5)
        pt.setBrush(knob)
        pt.drawEllipse(QRectF(x, r.top() + 3, d, d))
        pt.end()


class SettingRow(QWidget):
    """One setting: its name and a line about it on the left, the control on
    the right (or underneath, `wide`). Clicking the words flips a switch.
    Search matches the title, the description and any `keywords`. `key`
    names it for links ('runner'; the page makes it 'playing.runner')."""

    def __init__(self, title: str, desc: str = '', control=None, wide: bool = False,
                 keywords: str = '', field: bool = False, key: str = ''):
        super().__init__()
        self.key = key
        self.available = True             # False: doesn't apply right now (stays hidden)
        self.gate: SettingRow | None = None     # the row that makes this one apply
        self._match = True
        self._keys = f"{title} {desc} {keywords}".lower()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        self.rule = QFrame()
        self.rule.setObjectName("RowRule")
        self.rule.setFixedHeight(1)
        outer.addWidget(self.rule)
        lay = QVBoxLayout()
        lay.setContentsMargins(0, SP['3'], 0, SP['3'])
        lay.setSpacing(SP['2'])
        outer.addLayout(lay)
        top = QHBoxLayout()
        top.setSpacing(SP['4'])
        texts = QVBoxLayout()
        texts.setSpacing(SP['0_5'])
        self.title = label(title, "RowTitle", wrap=True)
        texts.addWidget(self.title)
        self.desc = label(desc, "Muted", wrap=True)
        texts.addWidget(self.desc)
        top.addLayout(texts, 1)
        self.switch = control if isinstance(control, Switch) else None
        if self.switch is not None and not control.accessibleName():
            control.setAccessibleName(title)
        holder = None
        if control is not None:
            holder = control if isinstance(control, QWidget) else QWidget()
            if isinstance(control, QLayout):
                control.setContentsMargins(0, 0, 0, 0)
                holder.setLayout(control)
            if field and not wide:
                holder.setMinimumWidth(FIELD_W[0])
                holder.setMaximumWidth(FIELD_W[1])
        if holder is not None and not wide:
            top.addWidget(holder, 1 if field else 0, Qt.AlignmentFlag.AlignVCenter)
        lay.addLayout(top)
        if holder is not None and wide:
            lay.addWidget(holder)
        self.error = label("", "RowError", wrap=True)
        lay.addWidget(self.error)
        self.note = label("", None, wrap=True)       # a caution, not an error
        self.note.setStyleSheet(f"color: {P['warning']};")
        lay.addWidget(self.note)
        # Only now: until `top` joined the row, its labels had no parent, and
        # showing one then would flash it up as a window of its own.
        self.desc.setHidden(not desc)
        self.error.hide()
        self.note.hide()

    FLASH_MS = 1200

    def flash(self):
        """Light the row up for a moment: the one a link or Ctrl+K opened
        (w-189). It fades out; without motion it holds, then goes."""
        self._lit = 1.0
        anim = getattr(self, '_flash', None)
        if anim is None:                       # children, so they die with the row
            anim = self._flash = QVariantAnimation(self)
            anim.setDuration(anim_ms(self.FLASH_MS, 'fade'))
            anim.setStartValue(1.0)
            anim.setEndValue(0.0)
            anim.setEasingCurve(QEasingCurve.Type.InQuad)
            anim.valueChanged.connect(self._flash_step)
            self._flash_off = QTimer(self)
            self._flash_off.setSingleShot(True)
            self._flash_off.setInterval(self.FLASH_MS)
            self._flash_off.timeout.connect(self._flash_end)
        anim.stop()
        self._flash_off.stop()
        if motion.on():
            anim.start()
        else:
            self._flash_off.start()
        self.update()

    def _flash_step(self, v):
        self._lit = float(v)
        self.update()

    def _flash_end(self):
        self._lit = 0.0
        self.update()

    def lit(self) -> float:
        return getattr(self, '_lit', 0.0)

    def paintEvent(self, ev):
        lit = self.lit()
        if lit > 0:
            c = qcolor(P['accent_16'])
            c.setAlphaF(c.alphaF() * lit)
            pt = QPainter(self)
            pt.setRenderHint(QPainter.RenderHint.Antialiasing)
            pt.setPen(Qt.PenStyle.NoPen)
            pt.setBrush(c)
            r = QRectF(self.rect()).adjusted(0, 1, 0, 0)    # under the hairline
            pt.drawRoundedRect(r, R['control'], R['control'])
            pt.end()
        super().paintEvent(ev)

    def set_note(self, text: str | None):
        self.note.setText(text or "")
        self.note.setVisible(bool(text))

    def set_description(self, text: str):
        self.desc.setText(text)
        self.desc.setVisible(bool(text))

    def set_error(self, text: str | None):
        self.error.setText(text or "")
        self.error.setVisible(bool(text))

    def matches(self, q: str) -> bool:
        return all(w in self._keys for w in q.split())

    def set_match(self, on: bool):
        self._match = on
        self.setVisible(self.available and on)

    def set_available(self, on: bool):
        self.available = on
        self.setVisible(on and self._match)

    def mouseReleaseEvent(self, ev):
        sw = self.switch
        if sw is not None and sw.isEnabled() and ev.button() == Qt.MouseButton.LeftButton:
            sw.toggle()
            sw.setFocus(Qt.FocusReason.MouseFocusReason)
        super().mouseReleaseEvent(ev)


class SettingsSection(QWidget):
    """A heading (icon, title, optional buttons on the right), a line saying
    what the group is for, and a card of SettingRows with a hairline
    between each two that are showing. No title: the card alone (Advanced)."""

    def __init__(self, key: str, title: str, glyph: str, desc: str = ''):
        super().__init__()
        self.key, self.title, self.glyph = key, title, glyph
        self.config_backed = True       # greyed while config.toml can't be read
        self._keys = f"{title} {desc}".lower() if title else ''
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(SP['2'])
        head = QHBoxLayout()
        head.setSpacing(SP['2'])
        self.head_widgets: list[QWidget] = []   # icon and title (an account sub-page hides them)
        if title:
            self.head_widgets = [icon_label(G[glyph], 17, P['accent']), label(title, "ShelfTitle")]
            for w in self.head_widgets:
                head.addWidget(w)
            head.addStretch()
            lay.addLayout(head)
        self.actions = head
        self.desc = label(desc, "Muted", wrap=True)
        lay.addWidget(self.desc)
        self.desc.setHidden(not desc)
        self.card = QFrame()
        self.card.setObjectName("Card")
        self.body = QVBoxLayout(self.card)
        self.body.setContentsMargins(SP['4'], SP['1'], SP['4'], SP['1'])
        self.body.setSpacing(0)
        lay.addWidget(self.card)
        self.rows: list[SettingRow] = []

    def add(self, row: SettingRow) -> SettingRow:
        self.body.addWidget(row)
        self.rows.append(row)
        self.relayout()
        return row

    def relayout(self):
        first = True
        for row in self.rows:
            if row.available and row._match:
                row.rule.setVisible(not first)
                first = False

    def match(self, q: str, whole: bool = False):
        """Mark the rows matching `q` (all of them when the group's own
        name matches, or `whole`)."""
        whole = whole or not q or bool(self._keys) and all(w in self._keys for w in q.split())
        for row in self.rows:
            row.set_match(whole or row.matches(q))

    def settle(self) -> int:
        """Show the group if any row is left showing; how many are."""
        n = sum(1 for r in self.rows if r.available and r._match)
        self.setVisible(n > 0)
        self.relayout()
        return n


class SettingsCategory(QWidget):
    """One place in the Settings list (Playing, Installing…): a heading,
    its groups, and an Advanced disclosure at the foot for the rarer rows.
    A group, or Advanced, hides while none of its rows applies."""

    def __init__(self, key: str, title: str, glyph: str, grad: str, desc: str):
        super().__init__()
        self.key, self.title, self.glyph, self.grad = key, title, glyph, grad
        self._own = f"{title} {desc}".lower()   # the category's own words
        self._keys = self._own                  # and every row's (the Ctrl+K palette)
        self._searching = False                 # Advanced opened by a search
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(0, 0, 0, 0)
        self.lay.setSpacing(SP['6'])
        head = QVBoxLayout()
        head.setSpacing(SP['1'])
        head.addWidget(label(title, "CategoryTitle"))
        head.addWidget(label(desc, "Muted", wrap=True))
        self.lay.addLayout(head)
        self.groups: list[SettingsSection] = []
        self.adv_body = SettingsSection(f'{key}.adv', '', 'tune')
        self.adv = Disclosure(f'settings-{key}-adv', "Advanced", G['tune'], self.adv_body)
        self.lay.addWidget(self.adv)

    def group(self, sec: SettingsSection) -> SettingsSection:
        self.lay.insertWidget(self.lay.count() - 1, sec)     # above Advanced
        self.groups.append(sec)
        return sec

    @property
    def rows(self) -> list[SettingRow]:
        return [r for sec in (*self.groups, self.adv_body) for r in sec.rows]

    def filter(self, q: str) -> int:
        """Show the rows matching `q` ('' = all that apply), opening Advanced
        while a search finds something in it; how many rows show."""
        whole = not q or all(w in self._own for w in q.split())
        secs = (*self.groups, self.adv_body)
        for sec in secs:
            sec.match(q, whole)
        for row in self.rows:                   # found, but off: show what turns it on
            if row.gate is not None and row._match and not row.available:
                row.gate.set_match(True)
        n = sum(sec.settle() for sec in self.groups)
        # Advanced's card: the Disclosure shows or hides it (open or not).
        more = sum(1 for r in self.adv_body.rows if r.available and r._match)
        self.adv_body.relayout()
        self.adv.setVisible(more > 0)
        self.adv.set_summary(f"{more} more")
        if q and more:
            if not self.adv.is_open:
                self.adv.set_open(True, remember=False)
                self._searching = True
        elif self._searching:
            self.adv.set_open(Disclosure.OPEN.get(self.adv.key, False), remember=False)
            self._searching = False
        return n + more


def _combo(items, min_w: int = 260) -> 'NoWheelCombo':
    box = NoWheelCombo()
    for text, val in items:
        box.addItem(text, val)
    box.setMinimumWidth(min_w)
    return box


class NavDot(QWidget):
    """The small dot on a nav item (Special events while an event is on)."""

    def __init__(self, button: QPushButton):
        super().__init__(button)
        self.setFixedSize(8, 8)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        lay = QHBoxLayout(button)
        lay.setContentsMargins(0, 0, SP['3'], 0)
        lay.addStretch(1)
        lay.addWidget(self, 0, Qt.AlignmentFlag.AlignVCenter)
        self.hide()

    def paintEvent(self, ev):
        pt = QPainter(self)
        pt.setRenderHint(QPainter.RenderHint.Antialiasing)
        pt.setPen(Qt.PenStyle.NoPen)
        pt.setBrush(QColor(P['warning']))
        pt.drawEllipse(self.rect())
        pt.end()


# Siblings, imported last: they import this module too, and every use
# below is inside a function, so the cycle resolves at call time.
from .details import Disclosure  # noqa: E402
from .ribbon import qcolor  # noqa: E402
from .widgets import icon_label, label, NoWheelCombo  # noqa: E402
