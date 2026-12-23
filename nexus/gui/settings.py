"""The Settings page: an Overview, then one category at a time (Look and
feel, Library, Playing, Installing, Alerts, Accounts and keys, System),
each in groups with an Advanced disclosure at its foot, and a search across
all of them. Everything saves itself — a switch or a menu when it
changes, a text field when you leave it — so there is no Save button to
find and nothing is lost by walking away."""

import html
import json
import os
import re
import time
from pathlib import Path

from PyQt6.QtCore import (pyqtProperty, pyqtSignal, QEasingCurve, QPointF, QPropertyAnimation, QRectF,
    Qt, QTimer, QUrl, QVariantAnimation)
from PyQt6.QtGui import (QBrush, QColor, QDesktopServices, QIcon, QKeySequence, QLinearGradient,
    QPainter, QPen, QRadialGradient, QShortcut)
from PyQt6.QtWidgets import (QAbstractButton, QApplication, QCheckBox, QFileDialog, QFrame,
    QGridLayout, QHBoxLayout, QLayout, QLineEdit, QPushButton, QScrollArea, QSizePolicy,
    QVBoxLayout, QWidget)

from datetime import date

from nexus import __version__, events, gamedb, localdeals, platform, stats, updates
from nexus.features import has
from nexus.platform import profile

from .accounts import friends_problem, friends_status_text
from .common import ATTRACT_MINUTES, CONFIG_PATH, HOME, INSTALL_BASE_DEFAULT, VOLUME_STEPS
from .theme import (_hex_ok, _mix, accent_hex, accent_pair, ACCENTS, APPEARANCE_DEFAULT,
    CORNERS, G, normalize_appearance, P, pill, PRESET_KEYS, PRESETS, R, R_BASE, SCALES, SP,
    THEMES)
from . import accounts, motion, seasons
from .motion import anim_ms
from .theme import MS

LOOKS_SHOWN = 5         # the built-in Looks; event Looks wait behind "Show more"
THEMES_SHOWN = 8        # the first dark themes; light, contrast and event ones behind it

SGDB_KEY_URL = 'https://www.steamgriddb.com/profile/preferences/api'
STEAM_KEY_URL = 'https://steamcommunity.com/dev/apikey'
STEAM_PRIVACY_URL = 'https://steamcommunity.com/my/edit/settings'
STEAM_KEY_ENV = 'STEAM_WEB_API_KEY'
ITAD_KEY_ENV = 'ITAD_API_KEY'
STEAM_KEY_RE = re.compile(r'^[0-9A-Fa-f]{32}$')
STEAMID_RE = re.compile(r'^7656119\d{10}$')
LOCAL_URL_RE = re.compile(r'^https?://(127\.0\.0\.1|localhost|\[::1\])(:\d+)?$')
FIELD_W = (200, 340)           # text fields on the right of a row: they share a narrow one
BLOCKED = {'NEXUS_NO_STATS': "NEXUS_NO_STATS", 'DO_NOT_TRACK': "DO_NOT_TRACK",
           'relay': "Send reports anonymously being off"}


class Swatch(QAbstractButton):
    """A colour (or theme preview, look preset, or gradient) to pick, painted;
    checkable and focusable so the controller can choose too."""

    def __init__(self, kind: str, value, tip: str, size=(30, 30)):
        super().__init__()
        self.kind, self.value = kind, value
        self.setCheckable(True)
        self.setToolTip(tip)
        self.setAccessibleName(tip)
        self.setFixedSize(*size)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        # Theme and preset previews paint at R_BASE (they show a look, not the
        # current one); the focus ring reads this radius, so it matches.
        rad = R_BASE['control'] if kind in ('theme', 'preset') else pill(size[1])
        self.setStyleSheet(f"border-radius: {rad}px;")

    def paintEvent(self, ev):
        pt = QPainter(self)
        pt.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(2, 2, -2, -2)
        pt.setPen(Qt.PenStyle.NoPen)
        if self.kind in ('theme', 'preset'):
            if self.kind == 'preset':
                look = PRESETS[self.value][1]
                t = THEMES[look['theme']][1]
                a, b = accent_pair(look['theme'], look['accent'], look['partner'])
                k = CORNERS[look['corners']]
            else:
                t, (a, b), k = THEMES[self.value][1], (P['accent'], P['accent']), 1.0
            rad = float(R_BASE['control'])
            pt.setBrush(QColor(t['base']))
            pt.drawRoundedRect(r, rad, rad)
            if self.kind == 'preset' and look['glow'] != 'off':
                pt.save()               # the glow, clipped to the preview
                pt.setClipRect(r.adjusted(1, 1, -1, -1))
                glow = QRadialGradient(QPointF(r.right() - 10, r.top() + 6), r.height() * 0.9)
                c = QColor(b)
                c.setAlphaF(0.55 if look['glow'] == 'vivid' else 0.3)
                glow.setColorAt(0.0, c)
                c.setAlphaF(0.0)
                glow.setColorAt(1.0, c)
                pt.setBrush(QBrush(glow))
                pt.drawRoundedRect(r, rad, rad)
                pt.restore()
            card = QRectF(r.left() + 8, r.top() + 8, r.width() * 0.55, r.height() - 16)
            pt.setBrush(QColor(_mix(t['base'], t['overlay'], 0.6)))
            pt.drawRoundedRect(card, 4 * k, 4 * k)
            pt.setBrush(QColor(t['text']))
            pt.drawRoundedRect(QRectF(card.left() + 6, card.top() + 7, card.width() - 18, 4), 2, 2)
            pt.setBrush(QColor(t['muted']))
            pt.drawRoundedRect(QRectF(card.left() + 6, card.top() + 15, card.width() - 28, 3), 1.5, 1.5)
            bar = QRectF(card.left() + 6, card.bottom() - 11, 26, 6)
            g = QLinearGradient(bar.topLeft(), bar.topRight())
            g.setColorAt(0.0, QColor(a))
            g.setColorAt(1.0, QColor(b))
            pt.setBrush(QBrush(g))
            pt.drawRoundedRect(bar, 3 * min(k, 1.0), 3 * min(k, 1.0))
            pt.setBrush(QColor(t['overlay_hi']))
            pt.drawEllipse(QPointF(r.right() - 16, r.center().y()), 7, 7)
            ring = r
        else:
            a, b = self.value if isinstance(self.value, tuple) else (self.value, self.value)
            g = QLinearGradient(r.topLeft(), r.bottomRight())
            g.setColorAt(0.0, QColor(a))
            g.setColorAt(1.0, QColor(b))
            pt.setBrush(QBrush(g))
            pt.drawEllipse(r.adjusted(3, 3, -3, -3))
            ring = r
        if self.isChecked():
            pt.setBrush(Qt.BrushStyle.NoBrush)
            pt.setPen(QPen(QColor(P['text']), 2.0))
            if self.kind in ('theme', 'preset'):
                pt.drawRoundedRect(ring, float(R_BASE['control']), float(R_BASE['control']))
            else:
                pt.drawEllipse(ring)
        pt.end()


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


class AccountsCategory(SettingsCategory):
    """Accounts and keys (w-237): a hub of account cards, or one account's
    sub-page (`view`: its header, then its own groups and Advanced rows).
    The rows stay this one category's, under the same keys; a search shows
    them in place like any other category's."""

    def __init__(self, *a):
        super().__init__(*a)
        self.view = ''                          # '' = the hub; else an account key
        self.hub = AccountsHub()
        self.header = AccountHeader()
        self.lay.insertWidget(1, self.header)  # under the title, above the groups
        self.lay.insertWidget(1, self.hub)
        self.header.hide()

    def account_of(self, row: str | None) -> str:
        """The account a row (short key) lives under ('' = none)."""
        if not row:
            return ''
        if row in accounts.BY_KEY:              # an account itself
            return row
        if row in accounts.ADV_OWNER:
            return accounts.ADV_OWNER[row]
        for sec in self.groups:
            if any(r.key.split('.', 1)[-1] == row for r in sec.rows):
                return accounts.account_of_group(sec.key) or ''
        return ''

    def _owner(self, row: SettingRow) -> str:
        short = row.key.split('.', 1)[-1]
        if short in accounts.ADV_OWNER:
            return accounts.ADV_OWNER[short]
        sec = next((s for s in self.groups if row in s.rows), None)
        return accounts.account_of_group(sec.key) if sec is not None else ''

    def filter(self, q: str) -> int:
        n = super().filter(q)
        view = '' if q else self.view
        acct = accounts.BY_KEY.get(view)
        self.hub.setVisible(not q and acct is None)
        self.header.setVisible(acct is not None)
        head = self.lay.itemAt(0).layout()     # the title: a sub-page has its crumb instead
        for i in range(head.count()):
            w = head.itemAt(i).widget()
            if w is not None:
                w.setVisible(acct is None)
        single = acct is not None and len(acct.groups) == 1
        for sec in self.groups:                 # the header speaks for a lone group
            for w in sec.head_widgets:
                w.setVisible(not single)
            sec.desc.setVisible(bool(sec.desc.text()) and not single)
        if q:
            return n
        for sec in self.groups:                 # the hub: cards only; a sub-page: its groups
            if acct is None or sec.key not in acct.groups:
                sec.hide()
        # Advanced: none on the hub; a sub-page keeps its own account's rows.
        for row in self.adv_body.rows:
            row.set_match(row._match and self._owner(row) == view)
        more = sum(1 for r in self.adv_body.rows if r.available and r._match)
        self.adv_body.relayout()
        self.adv.setVisible(more > 0)
        self.adv.set_summary(f"{more} more")
        return n

    def desc_of(self, key: str) -> str:
        acct = accounts.BY_KEY[key]
        if acct.desc:
            return acct.desc
        sec = next((s for s in self.groups if s.key == acct.groups[0]), None)
        return sec.desc.text() if sec is not None else ''


class AppearanceCard(SettingsSection):
    """Looks (one-click presets), theme, accent, gradient, glow, corners —
    applied as you click, saved straight away like everything else here."""
    changed = pyqtSignal(dict)
    customise = pyqtSignal(str)            # "Customise ›": the worn event's key

    def __init__(self):
        super().__init__('appearance', "Appearance", 'palette',
                         "How Nexus looks. Changes show at once.")
        self.ap = dict(APPEARANCE_DEFAULT)
        self._ev = (events.clean_events(None), ())    # (the events block, the catalogue)
        self._ev_cell = None
        self._ev_swatch = None
        reset = QPushButton("Reset")
        reset.setObjectName("Ghost")
        reset.setToolTip("Back to the default look")
        set_glyph_icon(reset, G['reset'], 14)
        reset.clicked.connect(lambda: self.load(dict(APPEARANCE_DEFAULT), emit=True))
        self.actions.addWidget(reset)

        self.groups: dict[str, list[Swatch]] = {}
        self._mores: dict[str, dict] = {}       # "Show more" per swatch group
        # Looks: a preview of each preset with its name under it.
        flow = FlowLayout(None, 0, SP['3'])
        for key, (name, _look) in PRESETS.items():
            cell = QWidget()
            col = QVBoxLayout(cell)
            col.setContentsMargins(0, 0, 0, 0)
            col.setSpacing(SP['1'])
            sw = Swatch('preset', key, name, (112, 60))
            sw.clicked.connect(lambda _=False, k=key: self._preset(k))
            col.addWidget(sw)
            col.addWidget(label(name, "Muted"), 0, Qt.AlignmentFlag.AlignHCenter)
            flow.addWidget(cell)
            self.groups.setdefault('preset', []).append(sw)
        self.preset_flow = flow
        self._more('preset', flow, LOOKS_SHOWN, "Looks")
        self.preset_row = self.add(SettingRow(
            "Looks", "Theme, accent, gradient, glow and corners in one click.", flow,
            wide=True, keywords="preset style quick neon contrast accessibility", key='looks'))
        flow = FlowLayout(None, 0, SP['2'])
        for key, (name, _t) in THEMES.items():
            sw = Swatch('theme', key, name, (96, 56))
            sw.clicked.connect(lambda _=False, k=key: self._set('theme', k))
            flow.addWidget(sw)
            self.groups.setdefault('theme', []).append(sw)
        self._more('theme', flow, THEMES_SHOWN, "themes")
        self.theme_row = self.add(SettingRow("Theme", "", flow, wide=True,
                                             keywords="dark light colours palette high contrast",
                                             key='theme'))

        row = FlowLayout(None, 0, SP['1_5'])     # wraps in a narrow window
        for key, hexv in ACCENTS.items():
            sw = Swatch('color', hexv, key.capitalize())
            sw.clicked.connect(lambda _=False, k=key: self._set('accent', k))
            row.addWidget(sw)
            self.groups.setdefault('accent', []).append(sw)
        self.custom = QLineEdit()
        self.custom.setPlaceholderText("#rrggbb")
        self.custom.setMaxLength(7)
        self.custom.setFixedWidth(96)
        self.custom.setToolTip("Any colour, as a hex code")
        self.custom.editingFinished.connect(self._custom)
        row.addWidget(self.custom)
        self.add(SettingRow("Accent colour", "Buttons, highlights and the focus ring.", row,
                            wide=True, keywords="color hex", key='accent'))

        row = FlowLayout(None, 0, SP['1_5'])
        self.partner_row = row
        self.add(SettingRow("Gradient", "A second colour the accent blends into.", row,
                            wide=True, keywords="color", key='gradient'))

        self.glow = SegmentedControl('pill', 32)
        for k, t in (('off', "Off"), ('subtle', "Subtle"), ('vivid', "Vivid")):
            self.glow.add(k, t)
        self.glow.changed.connect(lambda k: self._set('glow', k))
        self.add(SettingRow("Background glow", "Soft colour behind the pages.", self.glow,
                            key='glow'))
        self.motion = SegmentedControl('pill', 32)
        for k, t in (('full', "Full"), ('reduced', "Reduced"), ('off', "Off")):
            self.motion.add(k, t)
        self.motion.changed.connect(lambda k: self._set('motion', k))
        self.add(SettingRow("Motion", "Fades, slides and presses. Reduced keeps the fades; Off "
                            "snaps everything.", self.motion,
                            keywords="animation animations reduce reduced motion transitions",
                            key='motion'))
        self.art_tint = Switch()
        self.art_tint.toggled.connect(lambda on: self._set('art_tint', on))
        self.add(SettingRow("Tint the glow with game art",
                            "Takes its colour from the featured game. Needs the glow on.",
                            self.art_tint, key='art_tint'))

        self.snow = Switch()
        self.snow.toggled.connect(lambda on: self._set('snow', on))
        # Lives on the page of an event whose Looks snow (Festive), not here:
        # SettingsPage hands it to the event page.
        self.snow_row = SettingRow("Snowfall", "Light snow over the Stage and in Theatre. Part "
                                   "of the Festive and Frost looks.", self.snow,
                                   keywords="snow christmas winter festive", key='snow')

        self.size = SegmentedControl('pill', 32)
        for v in SCALES:
            self.size.add(str(v), f"{int(round(v * 100))}%")
        self.size.changed.connect(lambda k: self._set('scale', float(k)))
        self.add(SettingRow("Size", "Text and spacing everywhere — larger for a TV or a "
                            "high-resolution screen.", self.size,
                            keywords="scale zoom font bigger smaller dpi", key='size'))

        self.corners = SegmentedControl('pill', 32)
        for k, t in (('sharp', "Sharp"), ('default', "Soft"), ('round', "Round")):
            self.corners.add(k, t)
        self.corners.changed.connect(lambda k: self._set('corners', k))
        self.add(SettingRow("Corners", "How round cards, buttons and fields are.", self.corners,
                            keywords="radius", key='corners'))

    def _more(self, group: str, flow, shown: int, noun: str):
        """Only the first `shown` swatches of `group` until "Show more" (the
        one in use always shows); the rest, event ones included, stay a
        click away."""
        btn = QPushButton()
        btn.setObjectName("Ghost")
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.clicked.connect(lambda _=False, g=group: self._toggle_more(g))
        flow.addWidget(btn)
        self._mores[group] = {'btn': btn, 'shown': shown, 'open': False, 'noun': noun}

    def _toggle_more(self, group: str):
        m = self._mores[group]
        m['open'] = not m['open']
        self._sync_more()

    def _sync_more(self):
        for group, m in self._mores.items():
            sws = self.groups.get(group, [])
            hidden = 0
            for i, sw in enumerate(sws):
                cell = sw.parentWidget() if group == 'preset' else sw
                if cell is self._ev_cell:
                    continue
                show = m['open'] or i < m['shown'] or sw.isChecked()
                hidden += not show
                cell.setVisible(show)
            extra = len(sws) - m['shown']
            m['btn'].setVisible(extra > 0)
            m['btn'].setText("Show fewer" if m['open'] else f"Show more ({hidden})")
            m['btn'].setAccessibleName(f"Show fewer {m['noun']}" if m['open']
                                       else f"Show {hidden} more {m['noun']}")

    def _partners(self):
        clear_layout(self.partner_row)
        self.groups['partner'] = []
        accent = accent_hex(self.ap['accent'])
        sw = Swatch('color', (accent, accent), "None — solid accent")
        sw.clicked.connect(lambda _=False: self._set('partner', 'none'))
        self.partner_row.addWidget(sw)
        self.groups['partner'].append(sw)
        sw.key = 'none'
        for key, hexv in ACCENTS.items():
            if hexv == accent:
                continue
            sw = Swatch('color', (accent, hexv), f"{accent} → {key.capitalize()}")
            sw.key = key
            sw.clicked.connect(lambda _=False, k=key: self._set('partner', k))
            self.partner_row.addWidget(sw)
            self.groups['partner'].append(sw)

    def set_events(self, block: dict, cat):
        """The events (saved block, catalogue): while one of an event's Looks
        is worn, "Customise ›" shows in the Looks row (w-226)."""
        self._ev = (block, tuple(cat))
        self._sync_event()

    def _sync_event(self):
        """An event Look that is worn but not a swatch of its own gets one
        (only while worn), and "Customise ›" sits after the Looks."""
        if self._ev_cell is not None:
            if self._ev_swatch is not None:
                self.groups['preset'].remove(self._ev_swatch)
            self._ev_cell.hide()
            self._ev_cell.setParent(None)
            self._ev_cell.deleteLater()
        self._ev_cell = self._ev_swatch = None
        block, cat = self._ev
        got = seasons.worn(self.ap, block, cat) if cat else None
        if got is None:
            return
        ev = got[0]
        mine = seasons.look_part(self.ap)
        look = next(lk for lk in ev.looks
                    if seasons.look_part(normalize_appearance(lk)) == mine)
        cell = self._ev_cell = QWidget()
        col = QVBoxLayout(cell)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(SP['1'])
        if look['key'] in PRESETS and not any(sw.value == look['key']
                                              for sw in self.groups['preset']):
            sw = self._ev_swatch = Swatch('preset', look['key'], look['name'], (112, 60))
            sw.clicked.connect(lambda _=False, k=look['key']: self._preset(k))
            col.addWidget(sw)
            self.groups['preset'].append(sw)
            sw.setChecked(True)               # it is the Look worn
            col.addWidget(label(look['name'], "Muted"), 0, Qt.AlignmentFlag.AlignHCenter)
        link = self.customise_btn = QPushButton("Customise \u203a")
        link.setObjectName("Ghost")
        link.setToolTip(f"Your choices for {ev.name}")
        link.clicked.connect(lambda _=False, k=ev.key: self.customise.emit(k))
        col.addWidget(link, 0, Qt.AlignmentFlag.AlignHCenter)
        self.preset_flow.addWidget(cell)       # parented by the flow's host first
        cell.show()
        more = self._mores.get('preset')
        if more is not None:                   # "Show more" stays last
            self.preset_flow.removeWidget(more['btn'])
            self.preset_flow.addWidget(more['btn'])

    def load(self, ap: dict, emit=False):
        self.ap = normalize_appearance(ap)
        self._sync()
        if emit:
            self.changed.emit(dict(self.ap))

    def _sync(self):
        self._partners()
        self._sync_event()
        for sw in self.groups['theme']:
            sw.setChecked(sw.value == self.ap['theme'])
        for sw, key in zip(self.groups['accent'], ACCENTS):
            sw.setChecked(key == self.ap['accent'])
        for sw in self.groups['partner']:
            sw.setChecked(sw.key == self.ap['partner'])
        self.custom.setText(self.ap['accent'] if _hex_ok(self.ap['accent']) else "")
        self.theme_row.set_description(THEMES[self.ap['theme']][0])
        on = self._current_preset()
        for sw in self.groups['preset']:
            sw.setChecked(sw.value == on)
        self.glow.set_current(self.ap['glow'], animate=False)
        self.motion.set_current(self.ap['motion'], animate=False)
        self.corners.set_current(self.ap['corners'], animate=False)
        self.size.set_current(str(self.ap['scale']), animate=False)
        self.art_tint.blockSignals(True)
        self.art_tint.setChecked(self.ap['art_tint'])
        self.art_tint.blockSignals(False)
        self.art_tint.setEnabled(self.ap['glow'] != 'off')
        self.snow.blockSignals(True)
        self.snow.setChecked(self.ap['snow'])
        self.snow.blockSignals(False)
        self.snow.setEnabled(self.ap['glow'] != 'off' and self.ap['theme'] != 'contrast')
        self._sync_more()
        for grp in self.groups.values():
            for sw in grp:
                sw.update()

    def _set(self, key, value):
        if self.ap.get(key) == value:
            self._sync()
            return
        self.ap[key] = value
        if key == 'accent' and self.ap['partner'] not in ('none',) and \
                accent_hex(self.ap['partner']) == accent_hex(value):
            self.ap['partner'] = 'none'
        self._sync()
        self.changed.emit(dict(self.ap))

    def _current_preset(self) -> str | None:
        return next((k for k, (_n, look) in PRESETS.items()
                     if all(self.ap[f] == look[f] for f in PRESET_KEYS)), None)

    def _preset(self, key: str):
        """Apply a look: one change (one re-style), not five."""
        look = PRESETS[key][1]
        if all(self.ap[f] == look[f] for f in PRESET_KEYS):
            self._sync()
            return
        self.ap.update({f: look[f] for f in PRESET_KEYS})
        self._sync()
        self.changed.emit(dict(self.ap))

    def _custom(self):
        v = self.custom.text().strip()
        if not v.startswith('#'):
            v = '#' + v
        if _hex_ok(v):
            self._set('accent', v.lower())


def _combo(items, min_w: int = 260) -> 'NoWheelCombo':
    box = NoWheelCombo()
    for text, val in items:
        box.addItem(text, val)
    box.setMinimumWidth(min_w)
    return box


SESSIONS_NOTE = ("What you play in Nexus, with the store and title, goes to Game-db, where "
                 "your group sees it.")
LIBRARY_NOTE = ("Once a day, the Epic, GOG and Amazon games Heroic says you own, so Game-db "
                "can fill in their game pages here too.")
TOKEN_NOTE = "Kept in config.toml, readable only by you; data is cached 45 minutes."
FRIENDS_DESC = ("What your friends play and own, on Home, game pages and the Library. Nexus "
                "only reads what Steam already shows; nothing about you is sent anywhere.")
FRIENDS_KEY_NOTE = ("Free from Steam; any domain name works, such as localhost. Kept in "
                    "config.toml, readable only by you.")
GOG_DESC = ("Your GOG games, without Heroic: Nexus signs in to GOG itself and lists the games "
            "you own with Show owned.")
GOG_OPEN_NOTE = "Sign in on GOG's page in your browser. It ends on a blank page."
GOG_CODE_NOTE = ("Paste that blank page's whole address (or the code after code=), then "
                 "Connect. The sign-in is kept in its own file, readable only by you.")
EPIC_DESC = ("Your Epic games, without Heroic: Nexus signs in to Epic itself and lists the games "
             "you own with Show owned. Nexus uses the same sign-in method as Heroic and "
             "legendary. Epic doesn't support it officially.")
EPIC_OPEN_NOTE = "Sign in on Epic's page in your browser. It ends on a page of text with a code."
EPIC_CODE_NOTE = ("Paste that whole page (or just the code after authorizationCode), then "
                  "Connect. The sign-in is kept in its own file, readable only by you.")

# The store accounts of Settings > Accounts (one StoreAccount each). `status`, `sign_in`,
# `sign_out`: the CLI calls (the page never asks the store; the code goes on stdin).
# `sync`: a job the window follows (it asks the row's status again when it ends).
# `url`: the sign-in page's address, from the CLI when it's a call.
STORE_ACCOUNTS = (
    {'key': 'gog', 'label': "GOG", 'desc': GOG_DESC, 'open_note': GOG_OPEN_NOTE,
     'code_note': GOG_CODE_NOTE, 'code_label': "Code from GOG",
     'placeholder': "https://embed.gog.com/on_login_success?\u2026",
     'words': "gog galaxy account sign in login owned games store",
     'status': ['--store-status', 'gog', '--json'],
     'sign_in': ['--store-sign-in', 'gog', '--json'],
     'sign_out': ['--store-sign-out', 'gog', '--json'],
     'sync': ['--store-sync', 'gog'], 'job': True,
     'url': ['--store-sign-in-url', 'gog', '--json'], 'reading': "Reading your GOG games"},
    {'key': 'epic', 'label': "Epic Games", 'desc': EPIC_DESC, 'open_note': EPIC_OPEN_NOTE,
     'code_note': EPIC_CODE_NOTE, 'code_label': "Code from Epic",
     'placeholder': '{"authorizationCode": "\u2026"}',
     'words': "epic games account sign in login owned games store legendary",
     'status': ['--store-status', 'epic', '--json'],
     'sign_in': ['--store-sign-in', 'epic', '--json'],
     'sign_out': ['--store-sign-out', 'epic', '--json'],
     'sync': ['--store-sync', 'epic'], 'job': True,
     'url': ['--store-sign-in-url', 'epic', '--json'], 'reading': "Reading your Epic games"},
)


def store_status_text(st: dict | None, err: str = '', label: str = "GOG") -> str:
    """A store account row's line, from the CLI's --*-status."""
    if st is None:
        return f"Couldn't read the {label} sign-in: {err}" if err else "Looking\u2026"
    if not st.get('signed_in'):
        return "Not signed in."
    n = st.get('count') or 0
    line = f"Signed in: {n} game{'s' if n != 1 else ''}"
    when = accounts._when(st['synced_at']) if st.get('synced_at') else None
    return line + (f", read {when}." if when else ", not read yet.")


FRIENDS_PRIVACY_NOTE = ("Friends show what they own only when their game details are public "
                        "on Steam (\u201cfriends only\u201d counts as private). If Steam won't "
                        "list your friends, make your own friends list public too.")


def gamedb_friends_text(data: dict | None) -> str:
    """The Game-db friends row (w-84, receive-only): who shares with you,
    and that you share nothing; Nexus never offers to share."""
    n = ((data or {}).get('gamedb') or {}).get('count') or 0
    who = f"{n} {'person shares' if n == 1 else 'people share'} their library with you" \
        if n else "Nobody shares their library with you yet"
    return f"{who} \u00b7 You share: nothing"


def token_note(scopes) -> str:
    """The token row's description: what this token may do, as Game-db's
    v2/meta last said (meta.json; None = not asked yet)."""
    if scopes is None:
        return TOKEN_NOTE
    can = [what for scope, what in ((gamedb.SCOPE_SESSIONS, "upload play sessions"),
                                    (gamedb.SCOPE_LIBRARY, "send your library"))
           if scope in scopes]
    return ("Can read" + ''.join(f", {c}" for c in can[:-1])
            + (f" and {can[-1]}" if can else " only") + ". " + TOKEN_NOTE)


def torrent_problem(data: dict | None) -> str | None:
    """What the last torrent poll said went wrong (None: it answered, or
    no client is set up)."""
    data = data or {}
    if data.get('configured') is False:
        return None
    return (data.get('error') or {}).get('message') or None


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


# Old section keys (links, palette history) and where they live now.
OLD_KEYS = {'appearance': ('look', None), 'controls': ('playing', None),
            'running': ('playing', 'proton'), 'artwork': ('accounts', 'sgdb_key'),
            'gamedb': ('accounts', 'deals'), 'torrent': ('installing', 'torrent_client'),
            'background': ('alerts', 'agent'), 'backup': ('system', 'backup'),
            'about': ('system', 'version')}

# The six category cards on Overview (System gets quiet links instead).
OVERVIEW_CATS = ('look', 'library', 'playing', 'installing', 'alerts', 'accounts')


class SettingsOverview(QWidget):
    """Where Settings opens: who this Nexus is (a placeholder until the
    profile, phase 5), up to three things worth a look, a card per category
    saying what is set there, and quiet links into System."""
    wanted = pyqtSignal(str, str)       # (category, row) to open
    setup_wanted = pyqtSignal()

    def __init__(self, cats: dict[str, 'SettingsCategory']):
        super().__init__()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(SP['6'])
        card = QFrame()
        card.setObjectName("Card")
        h = QHBoxLayout(card)
        h.setContentsMargins(SP['5'], SP['5'], SP['5'], SP['5'])
        h.setSpacing(SP['4'])
        h.addWidget(GlyphBadge(G['settings'], 'dusk', 56), 0, Qt.AlignmentFlag.AlignVCenter)
        v = QVBoxLayout()
        v.setSpacing(SP['1'])
        v.addWidget(label("Your Nexus", "CategoryTitle"))
        v.addWidget(label(f"Nexus {__version__} on {platform.OS_NAME.capitalize()}", "Muted",
                          wrap=True))
        h.addLayout(v, 1)
        lay.addWidget(card)

        # Worth a look: three fixed rows, filled (or hidden) by set_worth.
        self.worth = SettingsSection('worth', "Worth a look", 'sparkles')
        self._targets: list[tuple[str, str]] = []
        self.worth_rows: list[SettingRow] = []
        for i in range(3):
            b = QPushButton()
            b.clicked.connect(lambda _=False, i=i: self.wanted.emit(*self._targets[i]))
            row = self.worth.add(SettingRow("", "", b))
            row.button = b
            self.worth_rows.append(row)
            self._targets.append(('overview', ''))
        lay.addWidget(self.worth)

        self.grid = QGridLayout()
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setHorizontalSpacing(SP['3'])
        self.grid.setVerticalSpacing(SP['3'])
        hold = QWidget()
        hold.setLayout(self.grid)
        lay.addWidget(hold)
        self.cards: dict[str, ClickRow] = {}
        self.lines: dict[str, ElideLabel] = {}
        for key in OVERVIEW_CATS:
            cat = cats[key]
            row = ClickRow()
            row.setObjectName("OverviewCard")
            row.setAccessibleName(cat.title)
            rl = QHBoxLayout(row)
            rl.setContentsMargins(SP['4'], SP['3'], SP['3'], SP['3'])
            rl.setSpacing(SP['3'])
            rl.addWidget(GlyphBadge(G[cat.glyph], cat.grad, 36), 0,
                         Qt.AlignmentFlag.AlignVCenter)
            tv = QVBoxLayout()
            tv.setSpacing(SP['0_5'])
            tv.addWidget(label(cat.title, "RowTitle"))
            line = ElideLabel("", "Muted")
            tv.addWidget(line)
            rl.addLayout(tv, 1)
            rl.addWidget(icon_label(G['chevron_right'], 16, P['muted']))
            for w in row.findChildren(QWidget):
                w.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
            row.clicked.connect(lambda k=key: self.wanted.emit(k, ''))
            self.cards[key] = row
            self.lines[key] = line
        self.set_columns(2)

        # System is a place you go for a task, not to browse: quiet links.
        links = QHBoxLayout()
        links.setContentsMargins(0, 0, 0, 0)
        links.setSpacing(SP['1'])
        links.addStretch()
        for text, glyph, target in (("Back up & move", 'save', 'backup'),
                                    ("Check for updates", 'update', 'check_updates'),
                                    ("Run setup again", 'refresh', None)):
            b = QPushButton(amp(text))
            b.setObjectName("Ghost")
            set_glyph_icon(b, G[glyph], 14, 'subtext', hover_role='text')
            if target:
                b.clicked.connect(lambda _=False, r=target: self.wanted.emit('system', r))
            else:
                b.clicked.connect(self.setup_wanted)
            links.addWidget(b)
        hold = QWidget()
        hold.setLayout(links)
        self.links = hold
        lay.addWidget(hold)

    def set_columns(self, n: int):
        """Two columns of cards, one in a narrow window."""
        for i, key in enumerate(OVERVIEW_CATS):
            card = self.cards[key]
            self.grid.removeWidget(card)
            self.grid.addWidget(card, i // n, i % n)
        for c in range(2):
            self.grid.setColumnStretch(c, 1 if c < n else 0)

    def set_states(self, lines: dict[str, str]):
        for key, text in lines.items():
            if key in self.lines:
                self.lines[key].setText(text)
                self.lines[key].setToolTip(text)

    def set_worth(self, items: list[tuple[str, str, str, str, str]]):
        """(title, line, button, category, row), at most three; none hides it."""
        for i, row in enumerate(self.worth_rows):
            item = items[i] if i < len(items) else None
            row.set_available(item is not None)
            if item is None:
                continue
            title, desc, button, cat, key = item
            row.title.setText(title)
            row.set_description(desc)
            row.button.setText(amp(button))
            self._targets[i] = (cat, key)
        self.worth.settle()


class StoreAccount:
    """One store's rows in Settings > Accounts (GOG, Epic: w-201, w-228).
    Signed out: the code field; signed in: what the CLI last read, Sync now
    and Sign out. The page never asks the store; the code reaches the CLI's
    sign-in on stdin. Its slots are bound methods of this object, and every
    answer may arrive after the page is gone (RuntimeError: ignored)."""

    def __init__(self, page, cat, spec: dict):
        self.page, self.spec = page, spec
        self.last, self.last_err = None, ''     # the CLI's last status answer (the card's)
        label = spec['label']
        sec = page._group(cat, spec['key'], label, 'library', spec['desc'], config_backed=False)
        words, key = spec['words'], spec['key']
        self.sync = QPushButton("Sync now")
        self.sync.setToolTip(f"Reads the games your {label} account owns now")
        self.sync.clicked.connect(self.do_sync)
        self.status_row = page._row(sec, f"{label} account", "Not signed in.", self.sync,
                                    keywords=words + " sync refresh status", key=f'{key}_account')
        sign_in = QPushButton(f"Open {label} sign-in")
        sign_in.setToolTip(f"Opens {label}'s sign-in page in the browser")
        sign_in.clicked.connect(self.open_sign_in)
        self.open_row = page._row(sec, f"Sign in to {label}", spec['open_note'], sign_in,
                                  keywords=words + " browser page", key=f'{key}_open')
        self.code = page._secret(QLineEdit())
        self.code.setPlaceholderText(spec['placeholder'])
        self.code.returnPressed.connect(self.connect_code)
        self.connect = QPushButton("Connect")
        self.connect.clicked.connect(self.connect_code)
        self.code_row = page._field_row(sec, spec['code_label'], spec['code_note'], self.code,
                                        extra=(self.connect,),
                                        keywords=words + " code paste connect",
                                        key=f'{key}_code')
        self.out = QPushButton("Sign out")
        self.out.clicked.connect(self.sign_out)
        self.out_row = page._row(sec, f"Sign out of {label}", "Forgets the sign-in and the "
                                 "game list on this PC.", self.out,
                                 keywords=words + " sign out log out forget",
                                 key=f'{key}_sign_out')
        self.show(False)

    def show(self, signed_in: bool, paste: bool | None = None):
        """Signed out (or refused): the code row; signed in: status and
        Sign out. `paste` shows the code row as well (sign in again)."""
        self.status_row.set_available(signed_in)
        self.out_row.set_available(signed_in)
        paste = not signed_in if paste is None else paste
        self.open_row.set_available(paste)
        self.code_row.set_available(paste)

    def open_sign_in(self):
        cli_json(self.spec['url'], self.open_url)

    def open_url(self, data, err):
        url = str((data or {}).get('url') or '')
        if url.startswith('https://'):
            QDesktopServices.openUrl(QUrl(url))

    def status(self):
        cli_json(self.spec['status'], self.status_done)

    def status_done(self, data, err):
        st = accounts.store_status(self.spec['key'], self.spec['label'], data, err)
        problem = (data or {}).get('error') or {}
        again = problem.get('kind') == 'auth'
        try:                                    # ran out: the card's words, not "Signed in"
            self.status_row.set_description(
                st.line if again else store_status_text(data, err, self.spec['label']))
        except RuntimeError:                    # the page is gone
            return
        signed_in = bool(data and data.get('signed_in'))
        self.status_row.set_error(problem.get('message') if problem else None)
        self.sync.setEnabled(signed_in and not again)
        self.show(signed_in, paste=True if again else None)
        self.last, self.last_err = data, err or ''
        self.page._sync_accounts()

    def connect_code(self):
        code = self.code.text().strip()
        if not code:
            return
        self.code.clear()                       # never kept in the page
        self.connect.setEnabled(False)
        self.code_row.set_error(None)
        self.code_row.set_note("Signing in\u2026")
        cli_json(self.spec['sign_in'], self.signed_in, stdin=code.encode())

    def signed_in(self, data, err):
        try:
            self.connect.setEnabled(True)
        except RuntimeError:                    # the page is gone
            return
        self.code_row.set_note(None)
        if not data or not data.get('signed_in'):
            label = self.spec['label']
            self.code_row.set_error(err or f"{label} didn't take that code. Open {label} "
                                           "sign-in and try again.")
            return
        self.show(True)
        self.status_row.set_description(f"Signed in. {self.spec['reading']}\u2026")
        self.status_row.set_error(None)
        self.last, self.last_err = {'signed_in': True, 'reading': True}, ''   # till the read ends
        self.page._sync_accounts()
        self.do_sync()

    def do_sync(self):
        self.page.request.emit(list(self.spec['sync']), self.spec['reading'], False, 'task')

    def sign_out(self):
        cli_json(self.spec['sign_out'], self.signed_out)

    def signed_out(self, data, err):
        try:
            self.status_done({'signed_in': False} if data is not None else None, err)
        except RuntimeError:
            return
        if data is not None:
            cli_cache_clear()
            self.page.library_stale.emit()      # the window reloads the Library


class SettingsPage(QWidget):
    """Edits the config.toml keys the GUI owns; everything else in the file
    (comments, unknown keys) is preserved by save_config(). Library
    preferences (controls, show-owned, appearance) go to library.json through
    the window, as signals."""
    request = pyqtSignal(list, str, bool, str)
    saved = pyqtSignal(bool)            # proton_changed
    controls_changed = pyqtSignal(dict)  # a library preference, applied at once
    background_changed = pyqtSignal(str, bool)   # ('agent' | 'tray', on)
    import_wanted = pyqtSignal(str)              # a settings file to look at, then import
    setup_wanted = pyqtSignal()                  # "Run setup again"
    whats_new_wanted = pyqtSignal()              # About: "What's new"
    update_found = pyqtSignal(dict)              # "Check for updates" found one (the Updater)
    update_wanted = pyqtSignal()                 # About: Update / Restart to update
    go_back_wanted = pyqtSignal()                # About: Go back to <version> (Linux git clone)
    sound_test_wanted = pyqtSignal()             # Controls: "Test sound"
    library_stale = pyqtSignal()                 # GOG signed out: its owned rows go
    event_act = pyqtSignal(str, str)             # Special events: (event key, try | use | back)
    event_knob = pyqtSignal(str, str, object)    # Customise: (event key, knob, value)

    NAV_W, RAIL_W = 228, 60
    COL_W, BASE_COL_W = 780, 1040  # the column; wider for the base profile's two (w-186)
    COMPACT_BELOW = 960            # narrower: the list becomes an icon rail

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self._compact = False
        page = QHBoxLayout(self)
        page.setContentsMargins(0, 0, 0, 0)
        page.setSpacing(0)
        page.addWidget(self._build_nav())
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        host = QWidget()
        self.scroll.setWidget(host)
        page.addWidget(self.scroll, 1)
        center = QHBoxLayout(host)
        center.setContentsMargins(SP['6'], SP['4'], SP['6'], SP['8'])
        center.addStretch(1)
        col = self.col = QWidget()
        col.setMaximumWidth(self.COL_W)
        col.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        center.addWidget(col, 6)
        center.addStretch(1)
        self.content = QVBoxLayout(col)
        self.content.setContentsMargins(0, 0, 0, 0)
        self.content.setSpacing(SP['6'])
        self.error = label("", "Banner", wrap=True)
        self.error.setContentsMargins(SP['3'], SP['2'], SP['3'], SP['2'])
        self.error.setVisible(False)
        self.content.addWidget(self.error)
        self.no_match = label("", "Empty", wrap=True)
        self.no_match.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        self.no_match.setVisible(False)
        self.content.addWidget(self.no_match)

        # One category shows at a time (Overview first); a search shows
        # every category with a match, one under the other.
        self.categories: dict[str, SettingsCategory] = {}
        self.groups: dict[str, SettingsSection] = {}    # 'installing.torrent'
        self.row_of: dict[QWidget, SettingRow] = {}
        self.base_page = None                   # Playing › Base launch profile (Linux)
        self.appearance = AppearanceCard()
        self._ev_state = {'block': events.clean_events(None), 'cat': seasons.SEASONS,
                          'today': None}
        self._win = None                        # the window, once attach()ed
        self.event_page = None
        self._build_look()
        self._build_events()
        self._build_library()
        self._build_playing()
        self._build_installing()
        self._build_alerts()
        self._build_accounts()
        self._build_system()
        for control, feature in ((self.heroic, 'heroic'), (self.runner, 'proton'),
                                 (self.proton, 'proton'), (self.al_proton, 'proton')):
            if not has(feature):                # a Linux-only setting
                self.row_of[control].set_available(False)
        self._index_rows()
        self._build_base_page()
        self._build_event_page()
        self.overview = SettingsOverview(self.categories)
        self.content.insertWidget(2, self.overview)
        self.overview.wanted.connect(self.open_at)
        self.overview.setup_wanted.connect(self.setup_wanted)
        self.appearance.changed.connect(self._appearance_changed)
        self._build_nav_items()
        self.content.addStretch()

        bar = self.scroll.verticalScrollBar()
        self._anim = QPropertyAnimation(bar, b"value", self)
        self._anim.setDuration(anim_ms(MS['slow']))
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._flash = QTimer(self)
        self._flash.setSingleShot(True)
        self._flash.setInterval(2500)
        self._flash.timeout.connect(self._saved_note_idle)
        for keys, slot in (("Ctrl+S", self.commit), ("Ctrl+F", self._focus_search)):
            sc = QShortcut(QKeySequence(keys), self)
            sc.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            sc.activated.connect(slot)

        self.cfg = {}
        self._current = 'overview'
        self._scroll_row: SettingRow | None = None
        self._torrent_problem: str | None = None
        self._proton_current = None
        self._loading = False
        self._loaded = False                    # nothing saves before the first load()
        self._pending = False                   # a text field edited, not yet saved
        self._invalid: dict[QWidget, str] = {}  # fields whose text can't be saved
        self.gamedb_changed = False
        self._agent_state = None
        self._wire()
        self.event_act.connect(self._win_act)
        self.event_knob.connect(self._win_knob)
        self.set_events(self._ev_state['block'])
        self._apply_filter()
        self._sync_accounts()

    # ---- building ----
    def _build_nav(self) -> QWidget:
        nav = self.nav = QWidget()
        nav.setObjectName("SettingsNav")
        nav.setFixedWidth(self.NAV_W)
        lay = QVBoxLayout(nav)
        lay.setContentsMargins(SP['5'], SP['4'], SP['3'], SP['4'])
        lay.setSpacing(SP['1'])
        # Title, save note and search: atop the list, or atop the content
        # when the window is narrow (see _set_compact).
        self.head = QWidget()
        head = QVBoxLayout(self.head)
        head.setContentsMargins(0, 0, 0, SP['2'])
        head.setSpacing(SP['1'])
        head.addWidget(label("Settings", "PageTitle"))
        self.saved_note = label("", "SavedNote", wrap=True)
        head.addWidget(self.saved_note)
        self._saved_note_idle()
        head.addSpacing(SP['2'])
        lay.addWidget(self.head)
        self.search = QLineEdit()
        self.search.setObjectName("SettingsSearch")
        self.search.setPlaceholderText("Search settings")
        self.search.setClearButtonEnabled(True)
        self.search.setFixedHeight(36)            # r_search is a pill at 36
        self.search.addAction(QIcon(glyph_pixmap(G['search'], P['muted'], 14)),
                              QLineEdit.ActionPosition.LeadingPosition)
        self.search.textChanged.connect(self._filter)
        head.addWidget(self.search)
        self.nav_lay = lay
        self.nav_btns: dict[str, QPushButton] = {}
        lay.addStretch()                        # the foot: the profile, later (phase 5)
        return nav

    def _build_nav_items(self):
        """Overview, the six categories, then System, each set a little apart."""
        at = self.nav_lay.indexOf(self.head) + 1
        items = [('overview', "Overview", 'grid'),
                 *((k, c.title, c.glyph) for k, c in self.categories.items())]
        for i, (key, title, glyph) in enumerate(items):
            if key in ('look', 'system'):
                self.nav_lay.insertSpacing(at, SP['3'])
                at += 1
            b = QPushButton(amp(title))
            b.setObjectName("NavItem")
            b.setAccessibleName(title)
            b.setCheckable(True)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            set_glyph_icon(b, G[glyph], 16, 'muted', on_role='accent')
            b.clicked.connect(lambda _=False, k=key: self.open_at(k))
            self.nav_lay.insertWidget(at, b)
            at += 1
            self.nav_btns[key] = b
            if key == 'events':
                self.event_dot = NavDot(b)
            if key == 'accounts':               # an account needs you (w-237)
                self.accounts_dot = NavDot(b)

    def _add_category(self, key: str, title: str, glyph: str, grad: str,
                      desc: str, cls=None) -> SettingsCategory:
        cat = (cls or SettingsCategory)(key, title, glyph, grad, desc)
        self.content.addWidget(cat)             # parented first, then hidden
        cat.hide()
        self.categories[key] = cat
        return cat

    def _group(self, cat: SettingsCategory, key: str, title: str, glyph: str,
               desc: str = '', config_backed: bool = True) -> SettingsSection:
        sec = cat.group(SettingsSection(key, title, glyph, desc))
        sec.config_backed = config_backed
        self.groups[f'{cat.key}.{key}'] = sec
        return sec

    def _index_rows(self):
        """Every row by its full key ('playing.runner'), for links and tests;
        the palette finds a category by its rows' words too."""
        self.rows: dict[str, SettingRow] = {}
        for cat in self.categories.values():
            for row in cat.rows:
                row.key = f'{cat.key}.{row.key}'
                self.rows[row.key] = row
                cat._keys += ' ' + row._keys

    def _row(self, sec, title, desc, control, **kw) -> SettingRow:
        row = sec.add(SettingRow(title, desc, control, **kw))
        widget = control if isinstance(control, QWidget) else None
        if widget is not None:
            self.row_of[widget] = row
        return row

    def _field_row(self, sec, title, desc, edit, browse=False, extra=(), **kw) -> SettingRow:
        """A text field (plus a folder button or other buttons) on the right."""
        lay = QHBoxLayout()
        lay.setSpacing(SP['1_5'])
        lay.addWidget(edit, 1)
        if browse:
            b = QPushButton()
            b.setToolTip("Choose a folder")
            b.setFixedWidth(36)
            set_glyph_icon(b, G['folder'], 15)
            b.clicked.connect(lambda: self._browse(edit))
            lay.addWidget(b)
        for w in extra:
            lay.addWidget(w)
        row = sec.add(SettingRow(title, desc, lay, field=True, **kw))
        self.row_of[edit] = row
        return row

    @staticmethod
    def _secret(edit: QLineEdit) -> QLineEdit:
        """A password-style field with an eye at its end to show it."""
        return secret_field(edit)

    def _build_look(self):
        cat = self._add_category('look', "Look and feel", 'palette', 'dusk',
                                 "Theme, accent, glow, size and corners, for the whole app.")
        cat.group(self.appearance)
        self.appearance.config_backed = False   # library.json, not config.toml
        self.groups['look.appearance'] = self.appearance

    def _build_events(self):
        cat = self._add_category('events', "Special events", 'calendar', 'dusk',
                                 "Limited-time looks, like Festive and the ones for game "
                                 "releases. Try one; your own look comes back after.")
        for key, title, glyph in (('now', "On now", 'sparkles'), ('coming', "Coming", 'calendar'),
                                  ('past', "Past", 'history')):
            sec = self._group(cat, key, title, glyph, config_backed=False)
            sec.card.setObjectName("EventCards")          # cards stand on their own
            sec.body.setContentsMargins(0, 0, 0, 0)
            sec.body.setSpacing(SP['3'])
        self.appearance.customise.connect(self.open_event)

    def _build_event_page(self):
        from .event_panel import EventPage
        page = self.event_page = EventPage()
        page.back.connect(lambda: self.open_at('events'))
        page.act.connect(self.event_act)
        page.knob.connect(self.event_knob)
        page.set_snow_row(self.appearance.snow_row)   # Snowfall lives with Festive now
        self.content.addWidget(page)             # parented first, then hidden
        page.hide()

    def _build_library(self):
        cat = self._add_category('library', "Library", 'library', 'aurora',
                                 "Which games the library shows, the News page and artwork.")
        sec = self._group(cat, 'shows', "What it shows", 'library', config_backed=False)
        self.show_owned = Switch()
        self._row(sec, "Show games you own but haven't installed",
                  "Steam games through Game-db, GOG through your GOG sign-in (Nexus installs "
                  "them), and Epic, GOG and Amazon through Heroic.", self.show_owned,
                  keywords="owned uninstalled epic gog", key='owned')
        from .dashboard import DUP_ORDER           # the order a duplicate is kept in
        names = {'nexus': "Nexus", 'steam': "Steam", 'heroic': "Heroic", 'gog': "GOG",
                 'epic': "Epic"}
        order = ", then ".join(names[k] for k in DUP_ORDER if k != 'heroic' or has('heroic'))
        self.ctl_dedupe = _combo(((f"Show it once ({order})", True),
                                  ("Show every copy", False)))
        self._row(sec, "A game in several stores", "Which copies the library shows.",
                  self.ctl_dedupe, keywords="duplicate dedupe", key='dedupe')
        self.news = Switch()
        self._row(sec, "News page", "FitGirl's latest posts and news for your games. "
                  "Experimental.", self.news, keywords="feed", key='news')
        sec = self._group(cat, 'artwork', "Artwork", 'image',
                          "Covers, heroes and logos from SteamGridDB.")
        fill = QPushButton("Fetch now")
        set_glyph_icon(fill, G['download'], 14)
        fill.clicked.connect(lambda: self.request.emit(
            ['--fill-art'], "Fetching extra artwork from SteamGridDB", False, 'task'))
        self.fill_art = fill
        self._row(sec, "Fetch missing artwork", "For every game, Steam and Heroic too. "
                  "Art you picked yourself is kept.", fill, keywords="images download",
                  key='fill_art')

    def _build_playing(self):
        cat = self._add_category('playing', "Playing", 'gamepad', 'tide',
                                 "How games start from the mouse, the keyboard or the couch, "
                                 "and how Windows games run.")
        sec = self._group(cat, 'keys', "Mouse and keys", 'play',
                          "What clicks, keys and the controller's A do on a game. A game "
                          "that's running, busy or not installed always opens its page.",
                          config_backed=False)
        self.ctl_double = _combo((("Play the game", 'play'), ("Open its page", 'details')))
        self._row(sec, "Double-click a game", "", self.ctl_double, keywords="mouse",
                  key='double_click')
        self.ctl_a = _combo((("Open its page (press again to play)", 'details'),
                             ("Play the game", 'play')))
        self._row(sec, "Enter or controller A", "", self.ctl_a,
                  keywords="keyboard gamepad button", key='pad_a')
        # Theatre's own settings (w-63); its sheet on the couch shows the same.
        sec = self._group(cat, 'theatre', "Controller and Theatre", 'tv', config_backed=False)
        self.ctl_on_pad = Switch()
        self._row(sec, "Switch to Theatre when a controller connects",
                  "Only when you plug one in or turn it on.", self.ctl_on_pad,
                  keywords="gamepad tv auto", key='theatre_on_pad')
        self.ctl_start = _combo((("Never", 'never'), ("On a TV", 'tv'), ("Always", 'always')))
        self._row(sec, "Start Nexus in Theatre", "On a TV: when the screen is 32\" or bigger.",
                  self.ctl_start, keywords="tv couch startup launch", key='theatre_start')
        self.ctl_layout = _combo((("Tabs", 'tabs'), ("Ribbon", 'ribbon')))
        self._row(sec, "Theatre layout", "Tabs: rows of big tiles. Ribbon: categories on one "
                  "line, your games in a column under them.", self.ctl_layout,
                  keywords="tv couch ribbon categories", key='theatre_layout')
        self.ctl_ribbon = _combo((("Moves when you move", 'input'), ("Still", 'still'),
                                    ("Moving", 'live')))
        self._row(sec, "Ribbon background", "Moving uses more power. Always still with "
                  "reduced motion, Glow off or High contrast.", self.ctl_ribbon, keywords="tv motion animation wave",
                  key='ribbon_motion')
        self.ctl_classic = Switch()
        self._row(sec, "Classic colours", "The Ribbon's colour follows the month, its "
                  "brightness the time of day.", self.ctl_classic,
                  keywords="tv ribbon colour color month classic", key='ribbon_classic')
        self.ctl_attract = _combo([("Never" if not m else f"After {m} minutes idle", m)
                                   for m in ATTRACT_MINUTES])
        self._row(sec, "Theatre screensaver", "Shows off your games when Theatre mode sits "
                  "untouched.", self.ctl_attract, keywords="attract idle tv", key='attract')
        self.ctl_week = Switch()
        self._row(sec, "Your week on Theatre's Home", "Your play time this week, under "
                  "Jump back in.", self.ctl_week, keywords="playtime stats streak",
                  key='week_home')
        self.ctl_sounds = Switch()
        self.sounds_row = self._row(sec, "Menu sounds in Theatre", "Soft clicks as you move "
                                    "and select. They play in Theatre mode only.",
                                    self.ctl_sounds, keywords="audio sfx", key='sounds')
        self.ctl_volume = _combo([(f"{v}%", v) for v in VOLUME_STEPS])
        # Test sound plays here, outside Theatre and with sounds off (w-73).
        self.sound_test = QPushButton("Test sound")
        set_glyph_icon(self.sound_test, G['play'], 14)
        self.sound_test.clicked.connect(self.sound_test_wanted)
        vol = QHBoxLayout()
        vol.setSpacing(SP['1_5'])
        vol.addWidget(self.sound_test)
        vol.addWidget(self.ctl_volume)
        self.volume_row = self._row(sec, "Menu sound volume", "", vol,
                                    keywords="audio loud test", key='volume')
        self.row_of[self.ctl_volume] = self.volume_row
        self.ctl_sounds.toggled.connect(self.ctl_volume.setEnabled)
        self.ctl_layout.activated.connect(self._sync_ribbon_row)
        sec = self._group(cat, 'windows', "Windows games", 'proton')
        self.proton = _combo(())
        self.proton.setToolTip("A game can override it on its page, under Launch")
        self._row(sec, "Proton version", "Used in launch.sh, Steam and Heroic. A game can "
                  "override it on its page.", self.proton, keywords="ge-proton compatibility",
                  key='proton')
        self.runner = _combo((("Automatic", 'auto'), ("umu-run + Proton", 'umu'),
                              ("Proton (direct)", 'proton'), ("System Wine", 'wine')))
        self._row(cat.adv_body, "Runner", "How Windows games start. Automatic uses umu-run "
                  "with Proton when it's installed, then Proton, then Wine.", self.runner,
                  keywords="umu wine backend", key='runner')
        # A save backup after each session whose saves changed (w-247).
        sec = self._group(cat, 'saves', "Saves", 'save')
        self.auto_saves = Switch()
        self._row(sec, "Back up saves after playing", "When you close a game whose saves "
                  "changed. The newest 3 automatic backups are kept, and the last one "
                  "of the day and of the two weeks before. The ones you make yourself "
                  "are never removed.", self.auto_saves,
                  keywords="save backup automatic restore progress",
                  key='auto_save_backup').set_available(has('save_backup'))
        # The base launch profile has a page of its own (w-186); the CLI keeps
        # it (launch_base.json), so nothing here goes near config.toml.
        sec = self._group(cat, 'launch', "Launch settings", 'tune', config_backed=False)
        self.btn_base = QPushButton("Open")
        self.btn_base.setAccessibleName("Open the base launch profile")
        self.btn_base.clicked.connect(lambda: self.open_at('base'))
        base_row = self._row(sec, "Base launch profile", "The switches every game starts "
                             "from: HDR, upscaling, frame cap, MangoHud and the rest.",
                             self.btn_base, key='base_profile',
                             keywords="launch options profile protongen defaults variables "
                                      "wrappers gamescope mangohud fsr hdr ntsync this pc "
                                      "detected tools new games apply all")
        base_row.set_available(has('launch_profiles'))

    def _build_base_page(self):
        """Playing › Base launch profile: a page beside the categories, made
        only where launch profiles exist (Linux), shown by open_at('base')."""
        if not has('launch_profiles'):
            return
        from .baseprofile import BaseProfilePage
        page = self.base_page = BaseProfilePage(load=False)
        page.request.connect(self.request)
        page.back.connect(self._base_back)
        self.content.addWidget(page)             # parented first, then hidden
        page.hide()

    def _base_back(self):
        """The "Playing" crumb: Playing, at the row the page opens from."""
        self.open_at('playing')
        self._scroll_row = self.rows.get('playing.base_profile')
        QTimer.singleShot(0, self._scroll_to_row)
        self.btn_base.setFocus(Qt.FocusReason.OtherFocusReason)

    def back_sub(self) -> bool:
        """B / Escape: the Steam chooser on the base page closes first."""
        return self.base_page is not None and self._current == 'base' \
            and self.base_page.back_sub()

    def owns_base_job(self, argv: list) -> bool:
        return self.base_page is not None and self.base_page.owns_base_job(argv)

    def base_job_done(self, argv: list, ok: bool, detail: str = ''):
        """The window: a base profile job finished (the page reads it again)."""
        if self.base_page is not None:
            self.base_page.job_done(argv, ok, detail)

    def _sync_ribbon_row(self, _i=None):
        """The Ribbon's background only means something under Ribbon."""
        self.ctl_ribbon.setEnabled(self.ctl_layout.currentData() == 'ribbon')

    def set_sound_problem(self, text: str):
        """Why menu sounds can't play ('' when they can), under the switch."""
        self.sounds_row.set_note(text)

    def _build_installing(self):
        cat = self._add_category('installing', "Installing", 'download', 'ember',
                                 "Where games go, repacks, the torrent client and the "
                                 "shortcuts each new game gets.")
        adv = cat.adv_body
        sec = self._group(cat, 'where', "Where games go", 'folder')
        self.base = QLineEdit()
        self.base.setPlaceholderText(INSTALL_BASE_DEFAULT)
        self._field_row(sec, "Install games to", "Each game gets its own folder here.",
                        self.base, browse=True, keywords="folder path location", key='base')
        self.base.textChanged.connect(self._check_base)    # typed or picked
        self._check_base()
        sec = self._group(cat, 'repacks', "Repacks", 'download')
        self.repacks = Switch()
        self._row(sec, "Repack features", "Installing repacks, watching download folders, "
                  "FitGirl matches on Deals, repack update alerts and the torrent client. Off: "
                  "Nexus is a launcher for your other games.", self.repacks,
                  keywords="fitgirl repack torrent downloads", key='repacks')
        self._repack_rows = []
        self.scan_dir = QLineEdit()
        self.scan_dir.setPlaceholderText(str(HOME / 'Downloads'))
        self._repack_rows.append(self._field_row(
            sec, "Look for repacks in", "Nexus says when a download here is ready to install.",
            self.scan_dir, browse=True, keywords="downloads folder scan", key='scan_dir'))
        self.scan_more = QLineEdit()
        self.scan_more.setPlaceholderText(f"e.g. {os.path.join('~', 'Games', 'Install')}")
        self._repack_rows.append(self._field_row(
            adv, "Also look in", "More folders to watch, separated by ;", self.scan_more,
            keywords="folders scan", key='scan_more'))
        self.unattended = Switch()
        self._repack_rows.append(self._row(
            sec, "Install without the setup window", "Runs FitGirl's installer silently; "
            "follow it in Activity.", self.unattended, keywords="silent unattended",
            key='unattended'))
        self.trash_repack = Switch()
        self._repack_rows.append(self._row(
            sec, "Move the repack to the Trash afterwards", "Frees the space once the game is "
            "installed. You can still restore it from the Trash.", self.trash_repack,
            keywords="delete cleanup", key='trash_repack'))
        if has('proton'):                       # innoextract is looked for on Linux only
            self.unpack = Switch()
            self._row(sec, "Unpack GOG installers without running them",
                      "Faster and quieter. Needs innoextract; falls back to the installer.",
                      self.unpack, keywords="innoextract gog extract installer", key='unpack')
        if has('native_games'):                 # a game GOG ships for Linux runs with no Proton
            self.native = Switch()
            self._row(sec, "Prefer Linux versions of GOG games",
                      "Install the Linux build when GOG has one. If it is older than the "
                      "Windows build, Nexus asks first.",
                      self.native, keywords="gog native linux build proton", key='native')
        self._build_torrent(cat)
        sec = self._group(cat, 'shortcuts', "Shortcuts for new games", 'link')
        self.steam = Switch()
        self._row(sec, "Add new games to Steam", "As a non-Steam game, with its artwork.",
                  self.steam, keywords="shortcut", key='steam')
        self.heroic = Switch()
        self._row(sec, "Add new games to Heroic", "", self.heroic, key='heroic')
        self.desktop = Switch()
        if has('desktop_entry'):
            self._row(sec, "Add new games to the app menu", "A launcher entry for each game.",
                      self.desktop, keywords="desktop entry", key='desktop')
        else:                                   # Windows: the same key, as .lnk shortcuts
            self._row(sec, "Start Menu shortcuts", "A shortcut for each new game, in the "
                      "Start Menu's Nexus folder.", self.desktop,
                      keywords="start menu shortcut lnk desktop app menu", key='desktop')

    def _build_torrent(self, cat: SettingsCategory):
        """Installing's Torrent client group; its login and seed ratio go
        under Advanced. Every row but Client needs a client chosen."""
        sec = self._group(cat, 'torrent', "Torrent client", 'magnet',
                          "For the Downloads page and Grab on Deals. The client must run on "
                          "this machine with remote control on: Transmission, Edit → "
                          "Preferences → Remote; qBittorrent, Tools → Options → Web UI.")
        adv = cat.adv_body
        self.tor_client = _combo((("Off", None), ("Transmission", 'transmission'),
                                  ("qBittorrent", 'qbittorrent')))
        gate = self._row(sec, "Client", "", self.tor_client,
                         keywords="transmission qbittorrent", key='torrent_client')
        self.tor_url = QLineEdit()
        self.tor_url.setPlaceholderText("http://127.0.0.1:9091")
        self.tor_rows = [self._field_row(sec, "Remote address", "", self.tor_url,
                                         keywords="url port rpc", key='torrent_url')]
        self.tor_dir = QLineEdit()
        self.tor_dir.setPlaceholderText("the client's own folder")
        self.tor_rows.append(self._field_row(sec, "Download to", "", self.tor_dir, browse=True,
                                             keywords="folder", key='torrent_dir'))
        self.tor_test = QPushButton("Test connection")
        self.tor_test.setToolTip("Asks the client for its version")
        self.tor_test.clicked.connect(self._test_torrent)
        self.tor_test_row = self._row(sec, "Check it works", "", self.tor_test,
                                      key='torrent_test')
        self.tor_result = self.tor_test_row.desc
        self.tor_rows.append(self.tor_test_row)
        self.tor_slow = Switch()
        self.tor_rows.append(self._row(
            sec, "Slow downloads while I play",
            "Nexus switches on the limits you set in the client for the alternative speed "
            "(turtle mode) while a game runs, and back when it ends; it sets none itself. "
            "Transmission starts at 50 KB/s. Left alone if the client already has them on "
            "or runs its own schedule.", self.tor_slow,
            keywords="slow limit speed bandwidth game playing lag turtle alternative",
            key='slow_while_playing'))
        self.tor_user = QLineEdit()
        self.tor_user.setPlaceholderText("only if the client asks for one")
        self.tor_rows.append(self._field_row(adv, "Torrent username", "", self.tor_user,
                                             keywords="torrent client login",
                                             key='torrent_user'))
        self.tor_pass = self._secret(QLineEdit())
        self.tor_rows.append(self._field_row(adv, "Torrent password", "", self.tor_pass,
                                             keywords="torrent client login",
                                             key='torrent_password'))
        self.tor_ratio = QLineEdit()
        self.tor_ratio.setPlaceholderText("the client's setting")
        self.tor_rows.append(self._field_row(adv, "Stop seeding at ratio",
                                             "A number like 1.5. Empty keeps seeding as the "
                                             "client says.", self.tor_ratio,
                                             keywords="seed share torrent", key='seed_ratio'))
        for row in self.tor_rows:
            row.gate = gate                     # a search finds them with the client to set

    def _build_alerts(self):
        cat = self._add_category('alerts', "Alerts", 'bell', 'dawn',
                                 "What Nexus tells you about, where, and whether it keeps "
                                 "watching while it's closed.")
        sec = self._group(cat, 'what', "What to tell you", 'bell',
                          "Each alert comes once, on the desktop and to your phone.")
        self.al_atl = Switch()
        self._row(sec, "A wishlist game hits its all-time low",
                  "Without Game-db, this needs an IsThereAnyDeal key (Accounts and keys).",
                  self.al_atl, keywords="price deal atl steam itad", key='atl')
        self.al_sale = _combo((("Off", 0), ("25% off or more", 25), ("50% off or more", 50),
                               ("75% off or more", 75)), 180)
        self._row(sec, "Any wishlist sale", "", self.al_sale, keywords="discount price deal",
                  key='sale')
        self.al_fitgirl = Switch()
        self._repack_rows.append(self._row(sec, "A wishlist game appears on FitGirl", "",
                                           self.al_fitgirl, keywords="repack", key='fitgirl'))
        self.al_updates = Switch()
        self._repack_rows.append(self._row(sec, "An installed game gets a repack update", "",
                                           self.al_updates, keywords="fitgirl",
                                           key='repack_updates'))
        self.al_proton = Switch()
        self._row(sec, "A new GE-Proton is out", "", self.al_proton, key='proton')
        self.al_free = Switch()
        self._row(sec, "A new free game on your services",
                  "Epic, Steam, GOG and the others you tick under Deals → Free.",
                  self.al_free, keywords="free giveaway claim epic gog steam itch", key='free')
        sec = self._group(cat, 'phone', "Send to your phone", 'cast',
                          "The ntfy topic or KDE Connect devices in config.toml [notify].")
        test = QPushButton("Send a test")
        set_glyph_icon(test, G['bell'], 14)
        test.clicked.connect(lambda: self.request.emit(
            ['--notify-test'], "Sending a test notification", False, 'task'))
        self._row(sec, "Try it", "Pushes a test message to your phone.", test,
                  keywords="notify ntfy kde connect", key='test')
        self._build_background(cat)

    def _build_background(self, cat: SettingsCategory):
        sec = self._group(cat, 'closed', "While Nexus is closed", 'power', config_backed=False)
        self.agent = Switch()
        self.agent.toggled.connect(self._agent_toggled)
        if has('systemd_agent'):
            self.agent.setToolTip("Runs `nexus-cli --agent` as a systemd user service: "
                                  "finished torrents install, ready repacks and alerts are "
                                  "announced, the FitGirl feed stays fresh")
            self.agent_row = self._row(sec, "Keep working while Nexus is closed", "",
                                       self.agent,
                                       keywords="agent systemd service alerts downloads",
                                       key='agent')
        else:
            # Windows: a Startup-folder shortcut to `nexus --hidden`; the
            # window then does the agent's work from the tray.
            self.agent.setToolTip("A shortcut in your Startup folder (shell:startup) that "
                                  "starts Nexus in the tray")
            self.agent_row = self._row(sec, "Start with Windows", "", self.agent,
                                       keywords="startup sign in login boot agent background "
                                       "alerts downloads tray", key='agent')
        self.agent_note = self.agent_row.desc
        self.tray = Switch()
        self.tray.toggled.connect(lambda on: self.controls_changed.emit({'close_to_tray': on}))
        self.tray_row = self._row(sec, "Close to the tray", "", self.tray,
                                  keywords="system tray minimise hidden", key='tray')
        self.tray_note = self.tray_row.desc

    def _build_accounts(self):
        cat = self._add_category('accounts', "Accounts and keys", 'link', 'aurora',
                                 "The stores you sign in to, and the services and keys "
                                 "Nexus uses: Game-db, SteamGridDB, Steam and your Steam "
                                 "friends.", AccountsCategory)
        self._friends_data = None               # the last --friends answer, for its card
        self._friends_err = ''                  # and why the last one failed
        cat.hub.details.connect(self._open_account)
        cat.hub.action.connect(self._account_action)
        cat.header.back.connect(self._accounts_back)
        sec = self._group(cat, 'gamedb', "Game-db", 'deals',
                          "Wishlist deals, upcoming releases and your backlog, from your "
                          "Game-db account.")
        adv = cat.adv_body
        self.gdb_enabled = Switch()
        self._row(sec, "Deals page", "Show it in the top bar.", self.gdb_enabled,
                  keywords="wishlist releases backlog", key='deals')
        self.gdb_url = QLineEdit()
        self.gdb_url.setPlaceholderText(gamedb.EXAMPLE_URL)
        self._field_row(sec, "Address", "", self.gdb_url, keywords="url server game-db",
                        key='gamedb_url')
        self.gdb_token = self._secret(QLineEdit())
        self.gdb_token.setPlaceholderText("gdb_…")
        get = QPushButton("Create one")
        get.setToolTip("Opens your Game-db account page in the browser")
        get.clicked.connect(self._open_gamedb_account)
        self.gdb_token_row = self._field_row(
            sec, "Desktop app token", TOKEN_NOTE, self.gdb_token, extra=(get,),
            keywords="key scope game-db", key='gamedb_token')
        self.gdb_games = Switch()
        self.gdb_games_row = self._row(
            sec, "Game details from Game-db", "", self.gdb_games,
            keywords="protondb howlongtobeat hltb igdb reviews early access", key='gamedb_games')
        self.gdb_sessions = Switch()
        self.gdb_sessions_row = self._row(
            sec, "Upload play sessions", SESSIONS_NOTE, self.gdb_sessions,
            keywords="play time history upload share group", key='sessions')
        self.gdb_library = Switch()
        self.gdb_library_row = self._row(
            sec, "Send my Heroic library", LIBRARY_NOTE, self.gdb_library,
            keywords="epic gog amazon heroic library igdb upload", key='heroic_library')
        self.gdb_other = Switch()
        self.gdb_other_row = self._row(
            adv, "Include games not from a store", "Repacks and other games too, as their "
            "title only: never a folder or a repack name.", self.gdb_other,
            keywords="repack play sessions upload game-db", key='sessions_other')
        self.gdb_sessions.toggled.connect(self.gdb_other.setEnabled)
        self.gdb_device = QLineEdit()
        self.gdb_device.setMaxLength(64)
        self.gdb_device.setPlaceholderText(gamedb.device_label())
        self._field_row(adv, "This PC's name", "How Game-db lists this Nexus on its account "
                        "page.", self.gdb_device, keywords="device hostname game-db",
                        key='device')
        # Play time back to the stores (w-261): opt-in, one switch each.
        sec = self._group(cat, 'store_time', "Play time for the stores", 'clock',
                          "After you play a game installed from Epic or GOG, tell the store "
                          "how long, so it shows there too.")
        self.epic_time = Switch()
        self._row(sec, "Send play time to Epic", "Only for games installed from your Epic "
                  "account. Sent when you close the game, or later if you're offline.",
                  self.epic_time, keywords="epic games playtime hours sync",
                  key='epic_playtime')
        self.gog_time = Switch()
        self._row(sec, "Send play time to GOG", "Only for games installed from your GOG "
                  "account. Sent when you close the game, or later if you're offline.",
                  self.gog_time, keywords="gog galaxy playtime hours sync", key='gog_playtime')
        sec = self._group(cat, 'sgdb', "SteamGridDB", 'image',
                          "Covers, heroes and logos for every game.")
        self.key = self._secret(QLineEdit())
        self.key.setPlaceholderText("not set")
        get = QPushButton("Get a key")
        get.setToolTip("Opens SteamGridDB's API page (free, needs an account)")
        get.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(SGDB_KEY_URL)))
        self._field_row(sec, "SteamGridDB API key", "Free from your SteamGridDB preferences. With a "
                        "key, game and folder names are sent to SteamGridDB to find covers.",
                        self.key, extra=(get,), keywords="sgdb token artwork", key='sgdb_key')
        sec = self._group(cat, 'steam', "Steam", 'steam')
        self.account = QLineEdit()
        self.account.setPlaceholderText("last signed in")
        self._field_row(sec, "Steam account", "Whose Steam gets the shortcuts. Leave empty for "
                        "the last one signed in.", self.account, keywords="profile user",
                        key='steam_account')
        sec = self._group(cat, 'itad', "Deals without Game-db", 'deals',
                          "With a Steam account on this PC, Deals shows your Steam wishlist "
                          "and what is on sale, with no Game-db.")
        self.itad_key = self._secret(QLineEdit())
        self.itad_key.setPlaceholderText("not set")
        get = QPushButton("Get a key")
        get.setToolTip("Opens IsThereAnyDeal's apps page (free, needs an account there)")
        get.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(localdeals.ITAD_KEY_URL)))
        self._field_row(sec, "IsThereAnyDeal key", "Optional. Adds the lowest price a game has "
                        "had, from IsThereAnyDeal. Game ids go to isthereanydeal.com; your "
                        "wishlist stays here.", self.itad_key, extra=(get,),
                        keywords="itad historical low deals wishlist price", key='itad_key')
        self._build_stores(cat)
        self._build_friends(cat)

    def _build_stores(self, cat):
        """Store accounts without Heroic (w-201 GOG, w-228 Epic): one
        StoreAccount per STORE_ACCOUNTS row. Each also answers to its old
        attribute names (gog_code, gog_sync, ...)."""
        self.stores = {}
        for spec in STORE_ACCOUNTS:
            acct = StoreAccount(self, cat, spec)
            self.stores[spec['key']] = acct
            for name in ('sync', 'status_row', 'open_row', 'code', 'connect', 'code_row',
                         'out', 'out_row'):
                setattr(self, f"{spec['key']}_{name}", getattr(acct, name))

    def _stores_status(self):
        for acct in self.stores.values():
            acct.status()

    def store_refresh(self, args):
        """The window: a --store-sync STORE job finished (that row reads again)."""
        acct = self.stores.get(args[0]) if args else None
        if acct is not None:
            acct.status()

    # ---- the accounts hub and sub-pages (w-237) ----
    def _account_statuses(self) -> dict:
        """Each account's card, from what the page already knows (nothing is asked)."""
        return accounts.all_statuses(
            [(k, a.spec['label'], a.last, a.last_err) for k, a in self.stores.items()],
            (self.gdb_enabled.isChecked(), bool(self.gdb_url.text().strip()),
             bool(self.gdb_token.text().strip() or os.environ.get('NEXUS_GAMEDB_TOKEN'))),
            bool(self.key.text().strip()),
            (self._friends_data, self.fr_enabled.isChecked(), self._friends_have_key(),
             '' if self._friends_data else self._friends_err))

    def _sync_accounts(self):
        """Cards, an open sub-page's header, the nav dot and Overview, now."""
        if not hasattr(self, 'fr_enabled'):      # still building
            return
        cat = self.categories['accounts']
        sts = self._account_statuses()
        seen = (sts, cat.view)
        if seen != getattr(self, '_accounts_seen', None):   # a keystroke elsewhere changes nothing
            self._accounts_seen = seen
            cat.hub.set_statuses(sts)
            if cat.view in sts:
                cat.header.set_status(sts[cat.view])
            dot = getattr(self, 'accounts_dot', None)
            if dot is not None:
                dot.setVisible(bool(accounts.needs(sts)))
        self._refresh_overview()

    def _open_account(self, key: str):
        """A card's Details: that account's sub-page."""
        if self.open_at('accounts', key):
            self.categories['accounts'].header.crumb.setFocus(Qt.FocusReason.OtherFocusReason)

    def _accounts_back(self):
        """The crumb: the hub, on the card it came from."""
        cat = self.categories['accounts']
        key = cat.view
        self.open_at('accounts')
        card = cat.hub.cards.get(key)
        if card is not None:
            card.more.setFocus(Qt.FocusReason.OtherFocusReason)

    def _account_action(self, key: str, verb: str):
        """A card's button: sync a store, refresh friends, or open the row that sees to it."""
        if verb == 'sync' and key in self.stores:
            self.stores[key].do_sync()
        elif verb == 'refresh':
            self._friends_refresh()
        else:
            st = self._account_statuses().get(key)
            self.open_at('accounts', (st.fix_row if st else None) or key)

    def _build_friends(self, cat):
        """Steam friends (w-80): the key, whose friends, and what the CLI last
        found. The page never asks Steam; Refresh now runs `--friends`."""
        sec = self._group(cat, 'friends', "Steam friends", 'friends', FRIENDS_DESC)
        words = "friends social who owns play together playing now steam"
        self.fr_enabled = Switch()
        self.fr_enabled_row = self._row(
            sec, "Show friends", "Needs a Steam Web API key.", self.fr_enabled,
            keywords=words, key='friends')
        self.fr_key = self._secret(QLineEdit())
        self.fr_key.setPlaceholderText("not set")
        get = QPushButton("Get a key")
        get.setToolTip("Opens Steam's Web API key page (free, needs a Steam account)")
        get.clicked.connect(self._open_steam_key_page)
        self.fr_key_row = self._field_row(
            sec, "Steam Web API key", FRIENDS_KEY_NOTE, self.fr_key, extra=(get,),
            keywords=words + " web api key token", key='steam_web_api_key')
        self.fr_whose_row = self._row(
            sec, "Whose friends", "The Steam account above.", None,
            keywords=words + " account profile steamid", key='friends_whose')
        self.fr_refresh = QPushButton("Refresh now")
        self.fr_refresh.setToolTip("Asks Steam for your friends now")
        self.fr_refresh.clicked.connect(self._friends_refresh)
        self.fr_status_row = self._row(
            sec, "Friends found", "Add a key to see your friends.", self.fr_refresh,
            keywords=words + " refresh status public private", key='friends_status')
        # w-84: Game-db friends, receive-only. No control: Nexus never offers
        # a share switch. Shown only once an answer carries Game-db friends.
        self.fr_gamedb_row = self._row(
            sec, "Game-db friends", gamedb_friends_text(None), None,
            keywords=words + " gamedb game-db share library grants", key='friends_gamedb')
        self.fr_gamedb_row.set_available(False)
        privacy = QPushButton("Privacy on Steam")
        privacy.setToolTip("Opens your Steam privacy settings in the browser")
        privacy.clicked.connect(self._open_steam_privacy)
        self._row(sec, "Who Nexus can see", FRIENDS_PRIVACY_NOTE, privacy,
                  keywords=words + " private public game details friends list privacy",
                  key='friends_privacy')
        self.fr_steamid = QLineEdit()
        self.fr_steamid.setMaxLength(17)
        self.fr_steamid.setPlaceholderText("the Steam account above")
        self._field_row(cat.adv_body, "Whose friends (SteamID64)", "17 digits, 7656119\u2026 "
                        "Leave empty for the Steam account above.", self.fr_steamid,
                        keywords=words + " steamid64 account", key='friends_steamid')
        self.fr_key.textChanged.connect(self._friends_key_changed)

    def _open_steam_key_page(self):
        QDesktopServices.openUrl(QUrl(STEAM_KEY_URL))

    def _open_steam_privacy(self):
        QDesktopServices.openUrl(QUrl(STEAM_PRIVACY_URL))

    def _friends_steam_key(self) -> bool:
        return bool(self.fr_key.text().strip() or os.environ.get(STEAM_KEY_ENV))

    def _friends_have_key(self) -> bool:
        """Can friends be asked for: a Steam key, or Game-db friends live
        (cache-only check, w-84)."""
        return self._friends_steam_key() or gamedb.friends_live()

    def _friends_key_changed(self, *_):
        """Show friends and Refresh now wait for a key (or Game-db friends)."""
        have, steam = self._friends_have_key(), self._friends_steam_key()
        self.fr_enabled.setEnabled(have)
        self.fr_enabled_row.set_description(
            "" if steam else "Steam friends need a Steam Web API key." if have
            else "Needs a Steam Web API key.")
        self.fr_refresh.setEnabled(have)

    def _friends_status(self, refresh: bool = False):
        """Ask the CLI (in the background, never Steam from here) what it has;
        `refresh` makes it ask Steam now."""
        if not self._friends_have_key():
            self.fr_status_row.set_description("Add a key to see your friends.")
            return
        self.fr_refresh.setEnabled(False)
        self.fr_status_row.set_description("Asking Steam\u2026" if refresh else "Looking\u2026")
        self.fr_status_row.set_error(None)
        self.fr_status_row.set_note(None)
        args = ['--friends', *(['--refresh'] if refresh else []), '--json']
        cli_json(args, self._friends_done, 120000 if refresh else 60000)

    def _friends_refresh(self):
        self.commit()                           # a key typed but not yet saved
        if self.fr_key in self._invalid:
            return
        self._friends_status(refresh=True)

    def _friends_done(self, data, err):
        try:
            self.fr_refresh.setEnabled(self._friends_have_key())
        except RuntimeError:                    # the page is gone
            return
        FRIENDS.set_answer(data)                # the game page and Library see it too
        if data:
            self._friends_data = data           # the Steam card (w-237)
        self._friends_err = '' if data else (err or "no answer")
        if data:
            acct = data.get('account') or {}
            who = acct.get('persona') or data.get('me')
            if acct.get('source') == 'config' and data.get('me'):
                self.fr_whose_row.set_description(f"SteamID64 {data['me']} (set under Advanced).")
            elif who:
                self.fr_whose_row.set_description(f"{who}, the Steam account above.")
            else:
                self.fr_whose_row.set_description("No Steam account found on this PC.")
        self.fr_status_row.set_description(friends_status_text(data, err))
        error, note = friends_problem(data)
        if (error or note) and data and data.get('gamedb') and \
                (data.get('error') or {}).get('kind') == 'no-key':
            error, note = None, None            # Game-db friends need no Steam key
        self.fr_status_row.set_error(error)
        self.fr_status_row.set_note(note)
        live = (data or {}).get('gamedb')
        self.fr_gamedb_row.set_available(bool(live))
        if live:
            self.fr_gamedb_row.set_description(gamedb_friends_text(data))
            gerr = live.get('error') or {}
            self.fr_gamedb_row.set_note(gerr.get('message') or None)
        self._sync_accounts()

    def _build_system(self):
        cat = self._add_category('system', "System", 'system', 'tide',
                                 "Back up and move, setup again, privacy, the version and updates.")
        sec = self._group(cat, 'backup', "Back up & move", 'save',
                          "Your settings in one file, for a new PC or a reinstall. Saves "
                          "aren't in it — each game has its own save backups.")
        row = QHBoxLayout()
        exp = QPushButton("Export…")
        set_glyph_icon(exp, G['download'], 14)
        exp.clicked.connect(self._export)
        imp = QPushButton("Import…")
        set_glyph_icon(imp, G['update'], 14)
        imp.clicked.connect(self._import)
        row.addWidget(exp)
        row.addWidget(imp)
        self._row(sec, "Settings file", "Settings, favourites, collections, notes, the "
                  "dashboard, the look, your game list and play history.", row,
                  keywords="backup export import move new pc restore artwork secrets token",
                  key='backup')
        sec = self._group(cat, 'setup', "Setup", 'wrench')
        again = QPushButton("Run setup again")
        again.clicked.connect(self.setup_wanted)
        self._row(sec, "First-run setup", "The welcome steps: how you play, where games go, "
                  "the look, and services to connect.", again,
                  keywords="welcome wizard onboarding first run", key='setup')
        self._build_privacy(cat)
        self._build_about(cat)
        # config.toml: what Settings doesn't show yet. Usable with a broken
        # file too: that is how it gets fixed.
        cat.adv_body.config_backed = False
        cfg = self.cfg_btn = QPushButton("Open")
        cfg.setAccessibleName("Open config.toml")
        cfg.setToolTip(str(CONFIG_PATH))
        set_glyph_icon(cfg, G['external'], 14)
        cfg.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(CONFIG_PATH))))
        self._row(cat.adv_body, "Open config.toml", f"{CONFIG_PATH}. Phone pushes ([notify]) "
                  "and a few rarer options live only here.", cfg,
                  keywords="config file toml edit notify ntfy", key='config_file')

    def _build_privacy(self, cat: SettingsCategory):
        """What leaves this computer, and only with a yes (w-102): the
        install count, what it sends, what it sent, and the reports relay."""
        sec = self._group(cat, 'privacy', "Privacy", 'shield',
                          "Nexus sends nothing about you on its own. These are the two things "
                          "it can send, both anonymous.")
        self.stats_count = Switch()
        self._stats_touched = False
        self.stats_row = self._row(
            sec, "Count this install",
            "Once a day at most: the version, the system and the language. No id, no "
            "games, no paths. It tells which systems Nexus is used on.", self.stats_count,
            keywords="privacy statistics stats telemetry analytics usage anonymous count "
                     "do not track", key='stats_count')
        self.stats_preview = self._peek_row(
            sec, "Show what is sent", "Exactly what the next count would carry.",
            'stats_preview', self._load_stats_preview)
        self.stats_sent = self._peek_row(
            sec, "Sent so far", "The counts sent from this computer, newest first (the "
            "last 100).", 'stats_sent', self._load_stats_sent)
        self.report_relay = Switch()
        self._row(sec, "Send reports anonymously",
                  "Report a problem can send a report through the Nexus relay, no GitHub "
                  "account needed. Off also stops the install count.", self.report_relay,
                  keywords="privacy bug report relay anonymous", key='report_relay')
        if has('steam_log'):                    # Steam's log is read on Linux only
            self.steam_log = Switch()
            self._row(sec, "Read Steam's game log",
                      "Play history also reads Steam's local game log, so games played while "
                      "Nexus was closed count. It stays on this computer and is never uploaded.",
                      self.steam_log,
                      keywords="privacy steam game log play history sessions import "
                               "closed", key='import_steam_log')
        self.ledger = Switch()
        self._row(sec, "Estimate play from play-time totals",
                  "A daily note of each game's total fills days Nexus missed (Heroic, Epic, "
                  "other devices), marked Estimated. Stays on this computer.", self.ledger,
                  keywords="privacy estimate play time totals ledger history heroic epic "
                           "missed days estimated", key='ledger')

    def _peek_row(self, sec, title: str, desc: str, key: str, fill) -> 'QLabel':
        """A row with a Show button that opens a read-only text under it,
        filled by `fill()` each time it opens."""
        btn = QPushButton("Show")
        btn.setCheckable(True)
        btn.setAccessibleName(title)
        row = self._row(sec, title, desc, btn, keywords="privacy install count", key=key)
        text = plain_label("", "ReportLine", wrap=True)
        text.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        row.layout().addWidget(text)           # in the row first, then hidden
        text.setContentsMargins(0, 0, 0, SP['3'])
        text.hide()

        def flip(on: bool):
            btn.setText("Hide" if on else "Show")
            text.setVisible(on)
            if on:
                text.setText("Asking…")
                fill()
        btn.toggled.connect(flip)
        text.button = btn
        return text

    def _load_stats_preview(self):
        cli_json(['--stats-preview', '--json'], self._stats_previewed, 15000)

    def _stats_previewed(self, data, err):
        try:
            if not data:
                self.stats_preview.setText(f"Couldn't ask: {err or 'no answer'}")
                return
            state = {'on': "On", 'off': "Off", 'unasked': "Not answered yet, so off",
                     'blocked': "On, but stopped by " + BLOCKED.get(data.get('blocked'), "?")
                     }.get(data.get('state'), "?")
            where = (data.get('url') or '') + '/v1/count' if data.get('url') else "nowhere"
            self.stats_preview.setText(f"{state}. Sent to {where}:\n\n"
                                       + stats.pretty(data.get('payload') or {}))
        except RuntimeError:
            pass

    def _load_stats_sent(self):
        cli_json(['--stats-sent', '--json'], self._stats_sent_loaded, 15000)

    def _stats_sent_loaded(self, data, err):
        try:
            if data is None:
                self.stats_sent.setText(f"Couldn't ask: {err or 'no answer'}")
                return
            rows = data.get('sent') or []
            lines = []
            for r in rows:
                a = r.get('answer') or {}
                answer = "counted" if a.get('status') == 'counted' else \
                    f"not counted ({a.get('error') or '?'})"
                lines.append(f"{str(r.get('at') or '?').replace('T', ' ').rstrip('Z')}  "
                             f"{answer}\n" + json.dumps(r.get('payload') or {},
                                                        separators=(', ', ': ')))
            self.stats_sent.setText("\n\n".join(lines) if lines else "Nothing sent yet.")
        except RuntimeError:
            pass

    def stats_sent_changed(self):
        """A count went out (the window's ping): an open "Sent so far" shows it."""
        if self.stats_sent.button.isChecked():
            self._load_stats_sent()

    def _play_sources_toggled(self, _on: bool):
        """The play numbers change with it (the play-time estimates' switch
        too): forget the answers Home and Play history are holding, then save."""
        if not self._loading:
            cli_cache_forget(['--history', '--json'])
            cli_cache_forget(['--insights', '--json'])
        self.commit()

    def _stats_toggled(self, _on: bool):
        if not self._loading:
            self._stats_touched = True
        self.commit()

    def _sync_stats_row(self, *_):
        """Say why the count can't send even when it's on."""
        why = stats.blocked({'report_relay': self.report_relay.isChecked()})
        self.stats_row.set_note(
            None if not why else
            f"Stopped: {why} is set in the environment." if why != 'relay' else
            "Stopped while Send reports anonymously is off.")

    def _build_about(self, cat: SettingsCategory):
        sec = self._group(cat, 'about', "About", 'info')
        self.version_row = self._row(sec, "Nexus version", "", None, keywords="about release",
                                     key='version')
        # Only while a newer Nexus is out (MainWindow.updater): the start-up
        # toast goes, this and Health's row stay until it's installed.
        self.update_btn = QPushButton("Update")
        self.update_btn.setObjectName("Primary")
        set_glyph_icon(self.update_btn, G['update'], 14)
        self.update_btn.clicked.connect(self.update_wanted)
        self.update_row = self._row(sec, "Update available", "", self.update_btn,
                                    keywords="new release upgrade version install",
                                    key='update')
        self.update_row.set_available(False)
        # Linux, after a one-click update of a git clone: back to the copy it
        # updated from (updates.go_back_offer; the Updater asks first).
        self.back_btn = QPushButton("Go back")
        set_glyph_icon(self.back_btn, G['refresh'], 14)
        self.back_btn.clicked.connect(self.go_back_wanted)
        self.back_row = self._row(sec, "Go back", "", self.back_btn,
                                  keywords="previous version downgrade rollback undo update",
                                  key='go_back')
        self.show_go_back()
        self.upd_btn = QPushButton("Check for updates")
        set_glyph_icon(self.upd_btn, G['refresh'], 14)
        self.upd_btn.clicked.connect(self._check_updates)
        self.upd_row = self._row(sec, "Check for updates", "", self.upd_btn,
                                 keywords="new release upgrade version", key='check_updates')
        self.upd_result = self.upd_row.desc
        self.upd_result.setTextFormat(Qt.TextFormat.RichText)
        self.upd_result.setOpenExternalLinks(True)
        news = QPushButton("What's new")
        set_glyph_icon(news, G['news'], 14)
        news.clicked.connect(self.whats_new_wanted)
        self._row(sec, "What's new", "The short notes for this version.", news,
                  keywords="release notes changelog changes", key='whats_new')
        self._show_version()

    def _show_version(self):
        """The version row: this build, and when the update answer was fetched."""
        t = updates.last_checked()
        when = time.strftime("%Y-%m-%d %H:%M", time.localtime(t)) if t else "never"
        self.version_row.set_description(f"Nexus {__version__} · last checked {when}")

    def show_go_back(self):
        """The Go back row: only after an update of a git clone (Linux)."""
        prev = updates.go_back_offer() if has('git_update') else None
        if prev:
            name = prev.get('version') or prev.get('ref')
            self.back_row.title.setText(f"Go back to Nexus {name}")
            self.back_row.set_description("If this version gives you trouble: Nexus closes, "
                                          "switches back and opens again.")
        self.back_row.set_available(bool(prev))

    def show_update(self, view: dict | None):
        """The Updater's state (Updater.view()); None hides the row."""
        self.update_row.set_available(view is not None)
        if view is not None:
            self.update_row.title.setText(view['title'])
            self.update_row.set_description(view['detail'])
            self.update_btn.setText(view['button'])
            self.update_btn.setEnabled(view['enabled'])
        self._refresh_overview()

    def _check_updates(self):
        """Ask GitHub (skipping the daily cache) off the GUI thread, then say what it found."""
        self.upd_btn.setEnabled(False)
        self.upd_row.set_description("Checking…")       # the row starts with no text, so its label is hidden
        in_thread(lambda: updates.check(force=True), self._updates_checked)

    def _updates_checked(self, r, err):
        self.upd_btn.setEnabled(True)
        r = r or {'state': 'failed'}
        state = r.get('state')
        git = updates.git_info(r)                       # Linux: a clone (w-168)
        if state == 'available' and (updates.in_app() or git.get('ok')):
            text = f"Nexus {html.escape(r['version'])} is available: Update is just above."
        elif state == 'available':
            why = f". Can't update in place: {html.escape(git['reason'])} " \
                if git.get('reason') else ': '
            text = (f"Nexus {html.escape(r['version'])} is available{why}"
                    f"<a href=\"{html.escape(r['url'], quote=True)}\">"
                    f"{'Download the installer' if r['url'].endswith('.exe') else 'Release page'}"
                    f"</a>")
        elif state == 'current':
            text = f"Nexus is up to date ({html.escape(r['version'])})."
        elif state == 'off':
            text = "Update checks are off ([updates] check = false in config.toml)."
        else:
            text = "Couldn't check for updates. Are you online?"
        self.upd_row.set_description(text)
        self._show_version()
        if state == 'available':
            self.update_found.emit({**{k: r.get(k, '') for k in
                                       ('version', 'url', 'page', 'installer', 'sums')},
                                    **({'git': r['git']} if 'git' in r else {})})

    def _export(self):
        """Export…: a modal (w-67) with what goes in the file, both off each
        time; its Export opens the system's save dialog, then the CLI writes
        the file."""
        body = QWidget()
        lay = QVBoxLayout(body)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(SP['3'])
        art, secrets = Switch(), Switch()
        for sw, title, desc in (
                (art, "Include artwork images",
                 "The covers and heroes you picked, not just which ones (bigger file)."),
                (secrets, "Include keys and passwords",
                 "SteamGridDB key, Game-db token, torrent password, ntfy token. Off: the "
                 "file is safe to share; this machine's own are kept on import.")):
            line = QHBoxLayout()
            line.setSpacing(SP['3'])
            col = QVBoxLayout()
            col.setSpacing(SP['0_5'])
            col.addWidget(label(title, "RowTitle", wrap=True))
            col.addWidget(label(desc, "Muted", wrap=True))
            line.addLayout(col, 1)
            sw.setAccessibleName(title)
            line.addWidget(sw, 0, Qt.AlignmentFlag.AlignVCenter)
            lay.addLayout(line)
        m = open_modal(self, "Export your settings", body, "Export",
                       lambda: self._export_to(art.isChecked(), secrets.isChecked()),
                       glyph=G['download'], sub="One file for a new PC or a reinstall. "
                       "Saves aren't in it.")
        if m is not None:
            for sw in (art, secrets):
                sw.toggled.connect(m.touched)

    def _export_to(self, art: bool, secrets: bool):
        import datetime
        default = str(HOME / f"nexus-settings-{datetime.date.today():%Y-%m-%d}.tar.gz")
        path, _ = QFileDialog.getSaveFileName(self, "Save your Nexus settings", default,
                                              "Nexus settings (*.tar.gz)")
        if not path:
            return
        args = ['--export-settings', path]
        if art:
            args.append('--with-art')
        if secrets:
            args.append('--with-secrets')
        self.request.emit(args, "Saving your settings", False, 'task')

    def _import(self):
        path, _ = QFileDialog.getOpenFileName(self, "Import Nexus settings", str(HOME),
                                              "Nexus settings (*.tar.gz *.tgz)")
        if path:
            self.import_wanted.emit(path)

    def _check_base(self, _text=None):
        warns = platform.install_base_warnings(
            Path(self.base.text().strip() or INSTALL_BASE_DEFAULT))
        self.row_of[self.base].set_note(
            "Not a good place for games: " + "; ".join(warns) + "." if warns else None)

    def _wire(self):
        """Switches and menus save when they change; text fields when you
        leave them (or press Enter). Library preferences go out as signals."""
        for e in (self.key, self.fr_key, self.fr_steamid, self.base, self.scan_dir,
                  self.scan_more, self.account,
                  self.gdb_url, self.gdb_token, self.gdb_device, self.itad_key, self.tor_url, self.tor_user, self.tor_pass,
                  self.tor_dir, self.tor_ratio):
            e.textChanged.connect(self._edited)
            e.editingFinished.connect(self.commit)
        self.repacks.toggled.connect(self._show_repacks)
        switches = [self.repacks, self.steam, self.desktop, self.heroic, self.news, self.unattended,
                    self.trash_repack, self.gdb_enabled, self.gdb_games, self.gdb_sessions,
                    self.gdb_other, self.gdb_library, self.fr_enabled, self.al_atl,
                    self.al_fitgirl, self.al_updates, self.al_proton, self.al_free,
                    self.tor_slow, self.auto_saves, self.epic_time, self.gog_time]
        if has('proton'):
            switches.append(self.unpack)
        if has('native_games'):
            switches.append(self.native)
        for c in switches:
            c.toggled.connect(self.commit)
        # Not in the loop: while [stats] count is unset, only a real flip may
        # write it, or any other save would answer the ask with "no".
        self.stats_count.toggled.connect(self._stats_toggled)
        self.report_relay.toggled.connect(self._sync_stats_row)
        self.report_relay.toggled.connect(self.commit)
        if hasattr(self, 'steam_log'):
            self.steam_log.toggled.connect(self._play_sources_toggled)
        self.ledger.toggled.connect(self._play_sources_toggled)
        for cb in (self.runner, self.proton, self.al_sale):
            cb.activated.connect(self.commit)
        self.tor_client.activated.connect(self._torrent_client_changed)
        for box, key in ((self.ctl_double, 'double_click'), (self.ctl_a, 'pad_a'),
                         (self.ctl_dedupe, 'dedupe'), (self.ctl_attract, 'attract'),
                         (self.ctl_start, 'theatre_start'), (self.ctl_volume, 'volume'),
                         (self.ctl_layout, 'theatre_layout'), (self.ctl_ribbon, 'ribbon_motion')):
            box.activated.connect(lambda _i, box=box, key=key: self.controls_changed.emit(
                {key: box.currentData()}))
        for sw, key in ((self.ctl_on_pad, 'theatre_on_pad'), (self.ctl_sounds, 'sounds'),
                        (self.ctl_week, 'week_home'), (self.ctl_classic, 'ribbon_classic')):
            sw.toggled.connect(lambda on, key=key: self.controls_changed.emit({key: on}))

    # ---- navigation and search ----
    def _show_repacks(self, on: bool):
        """Repack features off: their rows and the torrent client go away."""
        for row in (*self._repack_rows, self.row_of[self.tor_client], *self.tor_rows):
            row.set_available(on)
        if on:
            self._sync_torrent_rows()           # its address rows only with a client
        self._apply_filter()

    def open_at(self, cat: str = 'overview', row: str | None = None):
        """Show a category (old section keys work too: 'gamedb', 'torrent');
        with `row`, scroll it into view, opening Advanced if it lives there.
        Deals, Downloads, the art picker and Theatre link here. False when
        the category isn't here or the row doesn't apply (Ctrl+K then
        doesn't remember the pick)."""
        cat, alias = OLD_KEYS.get(cat, (cat, None))
        row = row or alias
        if (cat, row) == ('playing', 'base_profile') or cat == 'base':
            return self._open_base()
        if cat == 'event':
            return self.open_event(row or '')
        if cat == 'events':
            self.refresh_events()
        if cat != 'overview' and cat not in self.categories:
            return False
        self._current = cat
        if cat == 'accounts':                   # the hub, or the row's account (w-237)
            acc = self.categories['accounts']
            acc.view = acc.account_of(row)
            if acc.view:
                acc.header.load(accounts.BY_KEY[acc.view],
                                self._account_statuses().get(acc.view), acc.desc_of(acc.view))
        if self.search.text():
            self.search.blockSignals(True)
            self.search.clear()
            self.search.blockSignals(False)
        self._apply_filter()
        self._anim.stop()
        self.scroll.verticalScrollBar().setValue(0)
        if cat == 'overview':
            self._refresh_overview()
        if cat == 'accounts' and row in accounts.BY_KEY:
            return True                         # an account's sub-page, at its top
        target = self.rows.get(f'{cat}.{row}') if row else None
        if target is None or not target.available:
            return not row                      # the category still opens
        c = self.categories[cat]
        if target in c.adv_body.rows and not c.adv.is_open:
            c.adv.set_open(True, remember=False)
        self._scroll_row = target
        # Once the layout has settled: a page just shown may not have its
        # final geometry yet.
        QTimer.singleShot(0, self._scroll_to_row)
        return True

    def _open_base(self) -> bool:
        if self.base_page is None:
            return False
        self._current = 'base'
        if self.search.text():
            self.search.blockSignals(True)
            self.search.clear()
            self.search.blockSignals(False)
        self._apply_filter()
        self._anim.stop()
        self.scroll.verticalScrollBar().setValue(0)
        self._fit_base()
        self.base_page.load()
        return True

    def open_event(self, key: str) -> bool:
        """An event's page: its Looks, what it changes, the action and Customise.
        False for a key that isn't in the catalogue or is only a teaser."""
        ev = self._event(key)
        if ev is None or events.status(ev, self._today()) == 'coming':
            return False
        self._current = 'event'
        if self.search.text():
            self.search.blockSignals(True)
            self.search.clear()
            self.search.blockSignals(False)
        self._load_event_page(ev)
        self._apply_filter()
        self._anim.stop()
        self.scroll.verticalScrollBar().setValue(0)
        return True

    def _scroll_to_row(self):
        """The linked row a third of the way down the view."""
        row = self._scroll_row
        self._scroll_row = None
        if row is None or row.isHidden():
            return
        bar = self.scroll.verticalScrollBar()
        third = self.scroll.viewport().height() // 3
        target = min(bar.maximum(), max(0, self._top_of(row) - third))
        self._anim.stop()
        if motion.on() and self.isVisible() and abs(bar.value() - target) > 2:
            self._anim.setDuration(anim_ms(MS['slow']))
            self._anim.setStartValue(bar.value())
            self._anim.setEndValue(target)
            self._anim.start()
        else:
            bar.setValue(target)
        row.flash()                               # which row it was (w-189)

    def current_category(self) -> str:
        return self._current

    def unsaved_at(self) -> tuple[str, str | None]:
        """Where the first edit that can't be saved is: (category, row)."""
        for w in self._invalid:
            row = self.row_of.get(w)
            if row is not None:
                cat, _, key = row.key.partition('.')
                return cat, key
        return self._current, None

    def _top_of(self, w: QWidget) -> int:
        return w.mapTo(self.scroll.widget(), w.rect().topLeft()).y()

    def _show(self, keys: list[str]):
        """Show these pages (Overview, categories) and hide the rest: the
        new ones first, and focus out of one going away (else Qt throws it
        to the next focusable widget, wherever that is)."""
        pages = {'overview': self.overview, **self.categories}
        if self.base_page is not None:
            pages['base'] = self.base_page
        pages['event'] = self.event_page
        self.col.setMaximumWidth(self.BASE_COL_W if keys == ['base'] else self.COL_W)
        for k in keys:
            pages[k].show()
        fw = QApplication.focusWidget()
        for k, w in pages.items():
            if k in keys or w.isHidden():
                continue
            if fw is not None and w.isAncestorOf(fw):
                b = self.nav_btns.get(keys[0]) if keys else None
                (b if b is not None and not b.isHidden() else self.search).setFocus()
            w.hide()

    def _apply_filter(self):
        """Rows, groups, Advanced, pages and the list for the search now
        (or for the current category without one). Scroll stays put."""
        q = self.search.text().strip().lower()
        counts = {k: cat.filter(q) for k, cat in self.categories.items()}
        if not q:
            for b in self.nav_btns.values():
                b.show()
            self.no_match.hide()
            self._show([self._current])
            here = {'base': 'playing', 'event': 'events'}.get(self._current, self._current)
            for k, b in self.nav_btns.items():
                b.setChecked(k == here)
            return
        found = [k for k, n in counts.items() if n]
        # Every match, each under its category's heading; the list keeps
        # only those categories, and clicking one opens it.
        for k, b in self.nav_btns.items():
            b.setChecked(False)
            if k in found:
                b.show()
        self._show(found)
        for k, b in self.nav_btns.items():
            if k not in found:
                b.hide()
        self.no_match.setText(f"No settings match “{self.search.text().strip()}”."
                              if not found else "")
        self.no_match.setVisible(not found)

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        self._set_compact(self.width() < self.COMPACT_BELOW)
        self._fit_base()

    def _fit_base(self):
        if self.base_page is not None:
            nav = self.RAIL_W if self._compact else self.NAV_W
            self.base_page.fit(min(self.BASE_COL_W, self.width() - nav - 2 * SP['6']))

    def _set_compact(self, on: bool):
        if on == self._compact:
            return
        self._compact = on
        self.nav.setFixedWidth(self.RAIL_W if on else self.NAV_W)
        m = (SP['2'], SP['4'], SP['2'], SP['4']) if on else (SP['5'], SP['4'], SP['3'], SP['4'])
        self.nav_lay.setContentsMargins(*m)
        for b in self.nav_btns.values():
            name = b.accessibleName()
            b.setText("" if on else amp(name))
            b.setToolTip(name if on else "")
        if on:
            self.content.insertWidget(0, self.head)
        else:
            self.nav_lay.insertWidget(0, self.head)
        self.overview.set_columns(1 if on else 2)
        self.categories['accounts'].hub.set_columns(1 if on else 2)

    def _focus_search(self):
        self.search.setFocus(Qt.FocusReason.ShortcutFocusReason)
        self.search.selectAll()

    def _filter(self, _text: str):
        self._apply_filter()
        self._anim.stop()
        self.scroll.verticalScrollBar().setValue(0)

    # ---- Special events (w-226) ----
    def _today(self) -> date:
        return self._ev_state['today'] or profile.today()

    def _event(self, key: str):
        return next((e for e in self._ev_state['cat'] if e.key == key), None)

    def set_events(self, block: dict, cat=None, today: date | None = None):
        """The saved `events` block (and the catalogue, tests): the switches,
        the cards, the nav dot, the Looks row's link and an open event page."""
        st = self._ev_state
        st['block'] = block
        if cat is not None:
            st['cat'] = tuple(cat)
        if today is not None:
            st['today'] = today
        self._build_cards()
        self.appearance.set_events(block, st['cat'])
        dot = getattr(self, 'event_dot', None)
        if dot is not None:
            dot.setVisible(seasons.current(self._today(), st['cat']) is not None)
        if self.event_page is not None and self.event_page.ev is not None:
            ev = self._event(self.event_page.ev.key)
            if ev is not None and self._current == 'event':
                self._load_event_page(ev)

    def refresh_events(self):
        """Read the window's events again (it changes them without us)."""
        if self._win is not None:
            self.set_events(self._win.prefs.events, self._win._events_cat)

    def _build_cards(self):
        cat = self.categories['events']
        st = self._ev_state
        for key in [k for k in self.rows if k.startswith('events.')]:
            del self.rows[key]
        for key in ('now', 'coming', 'past'):
            sec = self.groups[f'events.{key}']
            for row in sec.rows:
                row.hide()
                sec.body.removeWidget(row)
                row.deleteLater()
            sec.rows.clear()
        sections = seasons.event_sections(st['cat'], st['block'], self._today())
        from .event_card import EventCard
        from .event_panel import panel_rows
        got = seasons.worn(self.appearance.ap, st['block'], st['cat'])
        worn = got[0].key if got is not None else None
        for key, items in sections.items():
            sec = self.groups[f'events.{key}']
            for ev, line, can_open in items:
                entry = st['block']['by_key'].get(ev.key) or {}
                knobs = seasons.knobs_for(ev, self.appearance.ap, entry.get('knobs'))
                words = ' '.join(filter(None, [ev.game] + ([r.title for r in panel_rows(
                    ev, knobs)] if can_open else [])))
                row = sec.add(EventCard(ev, key, line, knobs=knobs, worn=ev.key == worn,
                                        today=self._today(), keywords=words))
                row.tried.connect(lambda k: self.event_act.emit(k, 'try'))
                row.used.connect(lambda k: self.event_act.emit(k, 'use'))
                row.opened.connect(self.open_event)
                row.key = f'events.{ev.key}'
                self.rows[row.key] = row
        cat._keys = cat._own + ''.join(' ' + r._keys for r in cat.rows)
        if hasattr(self, "overview"):
            self._apply_filter()

    def _load_event_page(self, ev):
        st = self._ev_state
        entry = st['block']['by_key'].get(ev.key) or {}
        knobs = seasons.knobs_for(ev, self.appearance.ap, entry.get('knobs'))
        got = seasons.worn(self.appearance.ap, st['block'], st['cat'])
        self.event_page.load(ev, knobs, events.status(ev, self._today()),
                             got is not None and got[0].key == ev.key,
                             seasons.can_go_back(st['block'], ev.key), self._today())

    def attach(self, win):
        """Wire to the window: actions, knobs and the two switches (what
        MainWindow would connect; kept here so the window file stays as it is)."""
        self._win = win              # the signals are wired once, in __init__
        self.refresh_events()

    def showEvent(self, ev):
        super().showEvent(ev)
        w = self.window()
        if self._win is None and hasattr(w, 'set_event_knobs') and hasattr(w, 'prefs'):
            self.attach(w)
        elif self._win is not None:
            self.refresh_events()

    def _win_act(self, key: str, what: str):
        win, ev = self._win, self._event(key)
        if win is None or ev is None:
            return
        if what == 'try':
            win.try_season(ev, self._today())
        elif what == 'intro':
            win.play_intro(ev)
            return
        elif what == 'use':
            win.set_appearance({**win.prefs.appearance, **seasons.season_look(ev)})
        elif what == 'back':
            block, ap = seasons.back_to_mine(win.prefs.events, win.prefs.appearance)
            if ap is not None:
                win.prefs.events = block
                win.prefs.save()
                win.set_appearance(ap)
        self.appearance.load(win.prefs.appearance)
        self.refresh_events()

    def _win_knob(self, key: str, knob: str, value):
        if self._win is None:
            return
        self._win.set_event_knobs(key, {knob: value})
        st = self._ev_state
        st['block'] = self._win.prefs.events
        ev = self._event(key)
        ctl = self.event_page.panel.controls.get('background_strength')
        if ev is not None and ctl is not None:     # the strength row follows the background
            entry = st['block']['by_key'].get(key) or {}
            from .event_panel import STRENGTH_ON
            ctl.setEnabled(seasons.knobs_for(ev, self.appearance.ap, entry.get('knobs'))['background']
                           in STRENGTH_ON)
        if ev is not None:                          # "what it changes" follows the knobs
            from .event_panel import what_it_changes
            entry = st['block']['by_key'].get(key) or {}
            self.event_page.changes.setText(
                what_it_changes(ev, seasons.knobs_for(ev, self.appearance.ap, entry.get('knobs'))))

    # ---- Overview ----
    def _appearance_changed(self, _ap: dict):
        self._refresh_overview()

    def set_torrent_problem(self, text: str | None):
        """The last torrent poll's error (None: it answered), for Worth a look.
        Pushed by the window; Overview never asks the client itself."""
        self._torrent_problem = text or None
        self._refresh_overview()

    def _state_lines(self) -> dict[str, str]:
        """One line per category card: what is set there now."""
        ap = self.appearance.ap
        theme = THEMES[ap['theme']][0]
        accent = ap['accent'] if _hex_ok(ap['accent']) else ap['accent'].capitalize()
        lines = {'look': f"{theme} · {accent} · {int(round(ap['scale'] * 100))} %"}
        lines['library'] = " · ".join((
            "Owned games shown" if self.show_owned.isChecked() else "Installed games only",
            "News on" if self.news.isChecked() else "News off"))
        play = ("Double-click plays" if self.ctl_double.currentData() == 'play' else
                "Double-click opens the page")
        lines['playing'] = play + " · " + (f"Proton: {self.proton.currentText()}"
                                           if has('proton') else
                                           f"Theatre: {self.ctl_start.currentText()}")
        base = self.base.text().strip() or INSTALL_BASE_DEFAULT
        home = str(HOME)
        if base == home or base.startswith(home + os.sep):
            base = '~' + base[len(home):]
        lines['installing'] = base + " · " + ("repacks on" if self.repacks.isChecked() else
                                               "repacks off")
        switches = [sw for sw in (self.al_atl, self.al_fitgirl, self.al_updates, self.al_proton,
                                  self.al_free)
                    if self.row_of[sw].available]
        on = sum(sw.isChecked() for sw in switches) + bool(self.al_sale.currentData())
        lines['alerts'] = (f"{on} of {len(switches) + 1} on · " +
                           ("works while closed" if self.agent.isChecked() else
                            "only while Nexus is open"))
        lines['accounts'] = accounts.overview_line(self._account_statuses())
        return lines

    def _worth_a_look(self) -> list[tuple[str, str, str, str, str]]:
        """At most three things to see to, from what Nexus already knows
        (no check runs for this): (title, line, button, category, row)."""
        out = []
        if self.update_row.available:
            out.append((self.update_row.title.text(), self.update_row.desc.text(),
                        "Update", 'system', 'update'))
        if self.repacks.isChecked() and self.tor_client.currentData() is not None \
                and self._torrent_problem:
            out.append(("The torrent client didn't answer", self._torrent_problem,
                        "Check it", 'installing', 'torrent_test'))
        out += accounts.worth_items(self._account_statuses())      # needs-you only (w-237)
        return out[:3]

    def _refresh_overview(self):
        ov = getattr(self, 'overview', None)
        if ov is None:                          # still building
            return
        seen = (self._state_lines(), self._worth_a_look())
        if seen != getattr(self, '_overview_seen', None):    # nothing changed: no rebuild
            self._overview_seen = seen
            ov.set_states(seen[0])
            ov.set_worth(seen[1])

    # ---- the background agent and the tray ----
    def _agent_toggled(self, on: bool):
        if self._agent_state is not None and on != self._agent_state.get('enabled'):
            self.background_changed.emit('agent', on)

    def refresh_agent(self):
        """Ask the CLI how the background agent is doing."""
        def done(data, _err):
            try:
                self.set_agent_status(data or {})
            except RuntimeError:
                pass
        cli_json(['--agent-status', '--json'], done, 30000)

    def set_agent_status(self, s: dict):
        self._agent_state = s
        self.agent.blockSignals(True)
        self.agent.setChecked(bool(s.get('enabled')))
        self.agent.blockSignals(False)
        self.agent.update()
        self._refresh_overview()
        if s.get('startup') or not has('systemd_agent'):    # Windows: Start with Windows
            self.agent.setEnabled(True)
            self.agent_row.set_description(
                "On: Nexus opens in the tray when you sign in, and installs finished "
                "downloads and sends your alerts from there." if s.get('enabled') else
                "Opens Nexus in the tray when you sign in. Off now: downloads install and "
                "alerts come only while Nexus is open.")
            return
        self.agent.setEnabled(s.get('systemd', True) is not False)
        if s.get('systemd') is False:
            note = "Needs systemd (systemctl --user), which this system doesn't have."
        elif s.get('running'):
            when = (s.get('updated_at') or '')[11:16]
            note = "Running" + (f" — last checked at {when}." if when else ".")
            if s.get('installing'):
                note += " Installing: " + ", ".join(s['installing']) + "."
        elif s.get('enabled'):
            note = "On, but not running right now — it starts again within a minute."
        else:
            note = ("Installs finished downloads and sends your alerts. Off now: that happens "
                    "only while this window is open.")
        self.agent_row.set_description(note)

    def set_controls(self, controls: dict):
        for box, key in ((self.ctl_double, 'double_click'), (self.ctl_a, 'pad_a'),
                         (self.ctl_dedupe, 'dedupe'), (self.ctl_attract, 'attract'),
                         (self.ctl_start, 'theatre_start'), (self.ctl_volume, 'volume'),
                         (self.ctl_layout, 'theatre_layout'), (self.ctl_ribbon, 'ribbon_motion')):
            box.setCurrentIndex(max(0, box.findData(controls.get(key))))
        for sw, key in ((self.ctl_on_pad, 'theatre_on_pad'), (self.ctl_sounds, 'sounds'),
                        (self.ctl_week, 'week_home'), (self.ctl_classic, 'ribbon_classic')):
            sw.blockSignals(True)
            sw.setChecked(bool(controls.get(key)))
            sw.blockSignals(False)
        self.ctl_volume.setEnabled(bool(controls.get('sounds')))   # greyed while sounds are off
        self.ctl_ribbon.setEnabled(controls.get('theatre_layout') == 'ribbon')
        self.ctl_classic.setEnabled(controls.get('theatre_layout') == 'ribbon')
        self._refresh_overview()
        has_tray = tray_available()
        self.tray.blockSignals(True)
        self.tray.setChecked(bool(controls.get('close_to_tray')) and has_tray)
        self.tray.blockSignals(False)
        self.tray.setEnabled(has_tray)
        if not has('systemd_agent'):            # Windows: the notification area
            self.tray_row.set_description(
                "Closing the window keeps Nexus by the clock, with your recent games, "
                "downloads and Quit; notifications come from there too." if has_tray else
                "The notification area isn't available right now.")
            return
        self.tray_row.set_description(
            "Closing the window keeps Nexus in the tray, with your recent games, downloads "
            "and Quit. Start there with nexus\u00a0-\u2060-\u2060hidden." if has_tray else
            "No system tray here — on niri, a bar with a tray (waybar's \"tray\" module) "
            "provides one.")

    # ---- saving ----
    @property
    def dirty(self) -> bool:
        """An edit that isn't in config.toml yet: typed and not left, or
        left but not valid."""
        return self._pending or bool(self._invalid)

    def unsaved_reason(self) -> str:
        for w, msg in self._invalid.items():
            row = self.row_of.get(w)
            return f"{row.title.text()}: {msg}" if row else msg
        return ""

    def _edited(self, *_):
        if not self._loading:
            self._pending = True
            self._sync_accounts()               # a key typed: its card follows

    def _torrent_client_changed(self, *_):
        self._sync_torrent_rows()
        self.commit()

    def _sync_torrent_rows(self):
        on = self.tor_client.currentData() is not None and self.repacks.isChecked()
        for row in self.tor_rows:
            row.set_available(on)
        self._apply_filter()

    def _saved_note_idle(self):
        self.saved_note.setProperty('ok', False)
        self.saved_note.setText("Changes save as you make them.")
        self._repolish(self.saved_note)

    def _saved_note_flash(self):
        self.saved_note.setProperty('ok', True)
        self.saved_note.setText("✓ Saved")
        self._repolish(self.saved_note)
        self._flash.start()

    @staticmethod
    def _repolish(w):
        w.style().unpolish(w)
        w.style().polish(w)

    def commit(self, *_):
        """Save whatever differs from config.toml now (a no-op when nothing
        does). Ctrl+S, leaving a field and leaving the page all end here."""
        if self._loaded and not self._loading:
            self._save()
            self._sync_accounts()

    def _open_gamedb_account(self):
        try:
            if not self.gdb_url.text().strip():
                raise gamedb.GameDbError('config', "Enter your Game-db address first")
            page = gamedb.account_url(self.gdb_url.text())
        except gamedb.GameDbError as e:
            self.row_of[self.gdb_url].set_error(str(e))
            return
        QDesktopServices.openUrl(QUrl(page))

    def _test_torrent(self):
        """Save what's typed, then ask the client for its version."""
        self.commit()
        bad = [w for w in (self.tor_url, self.tor_ratio) if w in self._invalid]
        if bad:
            self.tor_test_row.set_description("✗ Fix the fields above first.")
            return
        self.tor_test.setEnabled(False)
        self.tor_test_row.set_description("Asking…")

        def done(data, err):
            try:
                self.tor_test.setEnabled(True)
            except RuntimeError:
                return
            if data and data.get('ok'):
                where = f" — downloads to {data['download_dir']}" if data.get('download_dir') else ''
                self.tor_test_row.set_description(
                    f"✓ {data.get('client')} {data.get('version')}{where}")
            else:
                msg = ((data or {}).get('error') or {}).get('message') or err or "no answer"
                self.tor_test_row.set_description(f"✗ {msg}")
        cli_json(['--torrent-test', '--json'], done, 15000)

    def _browse(self, edit: QLineEdit):
        d = QFileDialog.getExistingDirectory(self, "Choose folder",
                                             edit.text() or edit.placeholderText())
        if d:
            edit.setText(d)
            self.commit()

    def load(self):
        self._loading = True
        try:
            self._load()
        finally:
            self._loading = False
        self._loaded = True
        self._pending = False
        self._invalid.clear()
        for row in self.row_of.values():
            row.set_error(None)
        self._sync_accounts()                   # and Overview

    def _load(self):
        c = self.cfg = load_config()
        broken = bool(c.get('error'))
        self.error.setText(f"config.toml can't be read, so nothing here can be saved until "
                           f"it's fixed: {c['error']}" if broken else "")
        self.error.setVisible(broken)
        for sec in self.groups.values():
            if sec.config_backed:
                sec.card.setEnabled(not broken)
        for cat in self.categories.values():
            if cat.adv_body.config_backed:
                cat.adv_body.card.setEnabled(not broken)
        self.news.setEnabled(not broken)
        self.key.setText(c.get('api_key') or "")
        self.base.setText(c.get('install_base') or "")
        self.scan_dir.setText(c.get('scan_dir') or "")
        self.scan_more.setText("; ".join(c.get('scan_dirs') or []))
        self.unattended.setChecked(c.get('unattended', True))
        self.trash_repack.setChecked(c.get('trash_repack', False))
        self.auto_saves.setChecked(c.get('auto_save_backup', True))
        self.epic_time.setChecked(c.get('send_playtime_epic', False))
        self.gog_time.setChecked(c.get('send_playtime_gog', False))
        if has('proton'):
            self.unpack.setChecked(c.get('install_unpack', 'run') == 'extract')
        if has('native_games'):
            self.native.setChecked(c.get('prefer_native', True))
        self.runner.setCurrentIndex(max(0, self.runner.findData(c.get('runner') or 'auto')))
        self.account.setText(c.get('steam_account') or "")
        self.steam.setChecked(c.get('steam', True))
        self.desktop.setChecked(c.get('desktop', True))
        self.heroic.setChecked(c.get('heroic', True))
        self.news.setChecked(c.get('news', True))
        self.stats_count.setChecked(c.get('stats_count') is True)
        self._stats_touched = False
        self.report_relay.setChecked(c.get('report_relay', True))
        if hasattr(self, 'steam_log'):
            self.steam_log.setChecked(c.get('import_steam_log', True))
        self.ledger.setChecked(c.get('ledger', True))
        self._sync_stats_row()
        self.repacks.blockSignals(True)
        self.repacks.setChecked(c.get('repacks', True))
        self.repacks.blockSignals(False)
        self._show_repacks(self.repacks.isChecked())
        self.gdb_enabled.setChecked(c.get('gamedb_cfg_enabled', False))
        self.gdb_url.setText(c.get('gamedb_url') or "")
        env_token = bool(os.environ.get('NEXUS_GAMEDB_TOKEN'))
        self.gdb_token.setText("" if env_token else (c.get('gamedb_token') or ""))
        self.gdb_token.setEnabled(not env_token)
        self.gdb_token.setPlaceholderText("set by NEXUS_GAMEDB_TOKEN" if env_token else "gdb_…")
        self.gdb_games.setChecked(c.get('gamedb_games', True))
        self.gdb_device.setText(c.get('gamedb_device') or "")
        env_itad = bool(os.environ.get(ITAD_KEY_ENV))
        self.itad_key.setText("" if env_itad else (c.get('itad_key') or ""))
        self.itad_key.setEnabled(not env_itad)
        self.itad_key.setPlaceholderText(f"set by {ITAD_KEY_ENV}" if env_itad else "not set")
        env_key = bool(os.environ.get(STEAM_KEY_ENV))
        self.fr_key.setText("" if env_key else (c.get('steam_web_api_key') or ""))
        self.fr_key.setEnabled(not env_key)
        self.fr_key.setPlaceholderText(f"set by {STEAM_KEY_ENV}" if env_key else "not set")
        self.fr_enabled.setChecked(c.get('friends_enabled', False))
        self.fr_steamid.setText(c.get('friends_steamid') or "")
        self._friends_key_changed()
        self._friends_status()
        self._stores_status()
        self.gdb_token_row.set_description(token_note(gamedb.token_scopes()))
        self.gdb_sessions.setChecked(c.get('gamedb_upload_sessions', False))
        self.gdb_other.setChecked(c.get('gamedb_upload_other', False))
        self.gdb_other.setEnabled(self.gdb_sessions.isChecked())
        # Hidden when the server can't take sessions (meta.json; unknown shows them).
        ready = gamedb.write_status('sessions', gamedb.SCOPE_SESSIONS)
        for row in (self.gdb_sessions_row, self.gdb_other_row):
            row.set_available(ready != 'unavailable')
        self.gdb_sessions_row.set_description(
            gamedb.SCOPE_HINT[gamedb.SCOPE_SESSIONS] if ready == 'read_only' else SESSIONS_NOTE)
        self.gdb_library.setChecked(c.get('gamedb_upload_library', True))
        ready = gamedb.write_status('library', gamedb.SCOPE_LIBRARY)
        self.gdb_library_row.set_available(ready != 'unavailable' and has('heroic'))
        self.gdb_library_row.set_description(
            gamedb.SCOPE_HINT[gamedb.SCOPE_LIBRARY] if ready == 'read_only' else LIBRARY_NOTE)
        self._apply_filter()
        offered = gamedb.games_available()          # meta.json only; the GUI never asks Game-db
        self.gdb_games.setEnabled(offered is not False)
        self.gdb_games_row.set_description(
            "This Game-db doesn't offer them yet, so Nexus asks ProtonDB and HowLongToBeat "
            "itself." if offered is False else
            "ProtonDB, play length, reviews and Early Access for your library and wishlist "
            "come from Game-db (synced every 6 hours), so game pages don't ask those sites.")
        self.tor_client.setCurrentIndex(max(0, self.tor_client.findData(c.get('torrent_client'))))
        self._sync_torrent_rows()
        self.tor_url.setText(c.get('torrent_url') or "")
        self.tor_user.setText(c.get('torrent_username') or "")
        self.tor_pass.setText(c.get('torrent_password') or "")
        self.tor_dir.setText(c.get('torrent_download_dir') or "")
        r = c.get('torrent_seed_ratio')
        self.tor_ratio.setText("" if r is None else f"{r:g}")
        self.tor_slow.setChecked(c.get('slow_while_playing', False))
        self.tor_test_row.set_description("")
        for box, k in ((self.al_atl, 'atl'), (self.al_fitgirl, 'fitgirl'),
                       (self.al_updates, 'repack_updates'), (self.al_proton, 'proton')):
            box.setChecked(c.get(f'alerts_{k}', True))
        self.al_free.setChecked(c.get('alerts_free', False))
        cut = c.get('alerts_sale_min_cut', 0)
        if self.al_sale.findData(cut) < 0:               # a value set in config.toml by hand
            self.al_sale.addItem(f"{cut}% off or more", cut)
        self.al_sale.setCurrentIndex(max(0, self.al_sale.findData(cut)))
        self.refresh_agent()
        self._proton_current = c.get('proton') or c.get('heroic_proton')
        self.proton.clear()
        self.proton.addItem("Newest installed", None)
        if self._proton_current:
            self.proton.addItem(self._proton_current, self._proton_current)
            self.proton.setCurrentIndex(1)
        if not has('proton'):                   # no Proton row to fill (Windows)
            return

        def done(data, err):
            try:
                if data is None:
                    # Say so, rather than offering only "Newest installed".
                    self.proton.addItem(f"Couldn't list installed Protons ({err or 'error'})")
                    self.proton.model().item(self.proton.count() - 1).setEnabled(False)
                    return
                for p in data.get('protons', []):
                    if self.proton.findData(p['name']) < 0:
                        self.proton.addItem(p['name'], p['name'])
            except RuntimeError:
                pass
        cli_json(['--list-protons', '--json'], done)

    def _check(self, widget, ok: bool, msg: str) -> bool:
        """Show or clear `widget`'s error; False keeps its value out of the save."""
        row = self.row_of.get(widget)
        if ok:
            self._invalid.pop(widget, None)
            if row:
                row.set_error(None)
        else:
            self._invalid[widget] = msg
            if row:
                row.set_error(msg)
        return ok

    def _save(self):
        c = self.cfg
        if c.get('error'):
            return
        u = {}

        def put(section, key, new, old):
            if new != old:
                u[(section, key)] = new
        put('steamgriddb', 'api_key', self.key.text().strip() or None, c.get('api_key'))
        put('integrations', 'steam', self.steam.isChecked(), c.get('steam', True))
        put('integrations', 'desktop', self.desktop.isChecked(), c.get('desktop', True))
        put('integrations', 'heroic', self.heroic.isChecked(), c.get('heroic', True))
        put('news', 'enabled', self.news.isChecked(), c.get('news', True))
        if self._stats_touched or c.get('stats_count') is not None:
            put('stats', 'count', self.stats_count.isChecked(), c.get('stats_count'))
        put('report', 'relay', self.report_relay.isChecked(), c.get('report_relay', True))
        if hasattr(self, 'steam_log'):
            put('history', 'import_steam_log', self.steam_log.isChecked(),
                c.get('import_steam_log', True))
        put('history', 'ledger', self.ledger.isChecked(), c.get('ledger', True))
        put('repacks', 'enabled', self.repacks.isChecked(), c.get('repacks', True))
        gamedb_changed = False
        gurl = self.gdb_url.text().strip() or None
        msg = ""
        if gurl:
            try:
                gurl = gamedb.check_url(gurl)
            except gamedb.GameDbError as e:
                msg = str(e)
        if self._check(self.gdb_url, not msg, msg):
            gamedb_changed = gurl != c.get('gamedb_url')
            put('gamedb', 'url', gurl, c.get('gamedb_url'))
        gtok = self.gdb_token.text().strip() or None
        if self.gdb_token.isEnabled() and self._check(
                self.gdb_token, not gtok or bool(gamedb.TOKEN_RE.match(gtok)),
                "A Game-db token is gdb_ followed by 43 letters, digits, - or _."):
            gamedb_changed = gamedb_changed or gtok != c.get('gamedb_token')
            put('gamedb', 'token', gtok, c.get('gamedb_token'))
        put('gamedb', 'enabled', self.gdb_enabled.isChecked(), c.get('gamedb_cfg_enabled'))
        put('gamedb', 'games', self.gdb_games.isChecked(), c.get('gamedb_games', True))
        put('gamedb', 'upload_sessions', self.gdb_sessions.isChecked(),
            c.get('gamedb_upload_sessions', False))
        put('gamedb', 'upload_other', self.gdb_other.isChecked(),
            c.get('gamedb_upload_other', False))
        put('gamedb', 'upload_library', self.gdb_library.isChecked(),
            c.get('gamedb_upload_library', True))
        dev = self.gdb_device.text().strip() or None
        if self._check(self.gdb_device, not dev or gamedb.device_label(dev) == dev,
                       "A name without / or \\ and only plain letters, digits and "
                       "punctuation, up to 64."):
            put('gamedb', 'device', dev, c.get('gamedb_device'))
        turl = self.tor_url.text().strip().rstrip('/') or None
        if self._check(self.tor_url, not turl or bool(LOCAL_URL_RE.match(turl)),
                       "The client must be on this machine, like http://127.0.0.1:9091."):
            put('torrent', 'url', turl, c.get('torrent_url'))
        ratio = self.tor_ratio.text().strip().replace(',', '.') or None
        try:
            ok = ratio is None or float(ratio) >= 0
        except ValueError:
            ok = False
        if self._check(self.tor_ratio, ok, "A number, like 1.5 — or empty to keep seeding."):
            if (float(ratio) if ratio is not None else None) != c.get('torrent_seed_ratio'):
                u[('torrent', 'seed_ratio')] = ratio
        put('torrent', 'client', self.tor_client.currentData(), c.get('torrent_client'))
        put('torrent', 'username', self.tor_user.text().strip() or None,
            c.get('torrent_username'))
        put('torrent', 'password', self.tor_pass.text() or None, c.get('torrent_password'))
        put('torrent', 'download_dir', self.tor_dir.text().strip() or None,
            c.get('torrent_download_dir'))
        put('downloads', 'slow_while_playing', self.tor_slow.isChecked(),
            c.get('slow_while_playing', False))
        put('integrations', 'steam_account', self.account.text().strip() or None,
            c.get('steam_account'))
        n = len(u)
        fkey = self.fr_key.text().strip() or None
        if self.fr_key.isEnabled() and self._check(
                self.fr_key, not fkey or bool(STEAM_KEY_RE.match(fkey)),
                "A Steam Web API key is 32 letters and digits (0-9 and A-F)."):
            put('steam', 'web_api_key', fkey, c.get('steam_web_api_key'))
        if self.itad_key.isEnabled():
            put('itad', 'key', self.itad_key.text().strip() or None, c.get('itad_key'))
        put('friends', 'enabled', self.fr_enabled.isChecked(), c.get('friends_enabled', False))
        sid = self.fr_steamid.text().strip() or None
        if self._check(self.fr_steamid, not sid or bool(STEAMID_RE.match(sid)),
                       "A SteamID64 is 17 digits starting 7656119."):
            put('friends', 'steamid', sid, c.get('friends_steamid'))
        friends_changed = len(u) > n
        put('install', 'base', self.base.text().strip() or None, c.get('install_base'))
        put('install', 'scan_dir', self.scan_dir.text().strip() or None, c.get('scan_dir'))
        more = [d.strip() for d in self.scan_more.text().split(';') if d.strip()]
        put('install', 'scan_dirs', more or None, c.get('scan_dirs') or None)
        put('install', 'unattended', self.unattended.isChecked(), c.get('unattended', True))
        put('install', 'trash_repack', self.trash_repack.isChecked(),
            c.get('trash_repack', False))
        put('saves', 'auto_backup', self.auto_saves.isChecked(), c.get('auto_save_backup', True))
        put('epic', 'send_playtime', self.epic_time.isChecked(), c.get('send_playtime_epic', False))
        put('gog', 'send_playtime', self.gog_time.isChecked(), c.get('send_playtime_gog', False))
        if has('proton'):
            put('install', 'unpack', 'extract' if self.unpack.isChecked() else 'run',
                c.get('install_unpack', 'run'))
        if has('native_games'):
            put('gog', 'prefer_native', self.native.isChecked(), c.get('prefer_native', True))
        put('runner', 'backend', self.runner.currentData(), c.get('runner') or 'auto')
        for box, k in ((self.al_atl, 'atl'), (self.al_fitgirl, 'fitgirl'),
                       (self.al_updates, 'repack_updates'), (self.al_proton, 'proton')):
            put('alerts', k, box.isChecked(), c.get(f'alerts_{k}', True))
        put('alerts', 'free', self.al_free.isChecked(), c.get('alerts_free', False))
        put('alerts', 'sale_min_cut', self.al_sale.currentData(), c.get('alerts_sale_min_cut', 0))
        proton = self.proton.currentData()
        changed = proton != self._proton_current
        if changed:
            u[('runner', 'proton')] = proton
            u[('heroic', 'proton')] = None     # legacy key; [runner] proton replaces it
        self._pending = False
        if not u:
            return
        try:
            save_config(u)
        except (ConfigError, OSError) as e:
            self.error.setText(f"Couldn't save: {e}")
            self.error.setVisible(True)
            self._pending = True
            return
        self.error.setVisible(False)
        if gamedb_changed:
            gamedb.clear_cache()               # old account's data off the disk too
        self.gamedb_changed = gamedb_changed
        self._proton_current = proton
        self.cfg = load_config()
        if friends_changed:
            self._friends_status()
        self._saved_note_flash()
        self.saved.emit(changed)


# Siblings, imported last: they import this module too, and every use
# below is inside a function, so the cycle resolves at call time.
from .accounts_view import AccountHeader, AccountsHub  # noqa: E402
from .config import ConfigError, load_config, save_config  # noqa: E402
from .dashboard import ClickRow, GlyphBadge  # noqa: E402
from .details import Disclosure, ElideLabel  # noqa: E402
from .friends import FRIENDS  # noqa: E402
from .jobs import cli_cache_clear, cli_cache_forget, cli_json, in_thread  # noqa: E402
from .ribbon import qcolor  # noqa: E402
from .tray import tray_available  # noqa: E402
from .widgets import (amp, clear_layout, FlowLayout, glyph_pixmap, icon_label,  # noqa: E402
    label, NoWheelCombo, open_modal, plain_label, secret_field, SegmentedControl, set_glyph_icon)
