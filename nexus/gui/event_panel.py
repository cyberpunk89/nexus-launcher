"""The Customise panel and the event page (w-226, Settings › Special events).

One pure table (`panel_rows`) says which rows an event gets: only the knobs
its data file lists, with one set of labels. The desktop panel (`EventPanel`,
SegmentedControl and Switch rows) and Theatre's Event group (CouchRows) both
draw from it, and a change goes out as `changed(key, value)` for
MainWindow.set_event_knobs: no restyle.

`EventPage` is the page behind a card or the Looks row's "Customise ›": the
Looks as colour chips, the dates, what the event changes, the action (Try it
or Use this look; Using it with Back to my look) and the panel."""

from dataclasses import dataclass

from PyQt6.QtCore import pyqtSignal, QRectF, Qt
from PyQt6.QtGui import QColor, QPainter, QPainterPath
from PyQt6.QtWidgets import QHBoxLayout, QPushButton, QVBoxLayout, QWidget

from nexus import events
from nexus.platform import profile

from . import intro
from .settings_controls import SettingRow, SettingsSection, Switch
from .theme import G, P, scaled, SP, THEMES
from .widgets import crumb_row, label, SegmentedControl

SWITCH = ((False, "Off"), (True, "On"))

# knob: (title, help, {value: text}); bool knobs are switches.
LABELS = {
    'background': ("Background", "What is drawn behind Home and Theatre.",
                   {'none': "None", 'snow': "Snow", 'grain': "Grain", 'dots': "Dots",
                    'tint': "Tint", 'stone': "Stone"}),
    'background_strength': ("Background strength", "How strong the background is.",
                            {'off': "Off", 'subtle': "Subtle", 'full': "Full"}),
    'cover_screen': ("Cover screen", "What game covers wear: a fine screen, or cracked "
                     "glass on the cover you point at.",
                     {'off': "Off", 'subtle': "Subtle", 'crack': "Crack"}),
    'home_widget': ("Home widget", "What the event adds to Home.",
                    {'none': "None", 'advent': "Advent", 'countdown': "Countdown"}),
    'widget_art': ("Countdown art", "What the countdown is drawn on.",
                   {'sleeve': "Sleeve", 'plaque': "Plaque", 'crown': "Crown",
                    'player': "Record player"}),
    'theatre_bg': ("Theatre background", "What Theatre shows behind the games.",
                   {'none': "None", 'record': "Record", 'nave': "Nave"}),
    'theatre_intro': ("Theatre intro", "A short film the first time Theatre opens after Nexus "
                      "starts. Any button skips it.", None),
    'play_ticket': ("Ticket Play button", "Play (and Buy) drawn as a ticket.", None),
    'play_style': ("Play button", "A drip under Play when you point at it, and drips along "
                   "the top of Home's Stage. Plain takes both off.",
                   {'plain': "Plain", 'drip': "Drip"}),
    'jp_accents': ("Japanese accents", "A few headings with Japanese lettering.", None),
    'logo': ("Logo", "How the Nexus wordmark is drawn.",
             {'default': "Default", 'vertical': "Vertical", 'seal': "Seal", 'drip': "Drip"}),
    'era_shelf': ("Library by decade", "A Library row with your games by the decade they "
                  "came out.", None),
    'tour': ("On tour", "The town the show plays tonight, on the Home card and the Play "
             "ticket.", None),
    'sounds': ("Event sounds", "Music with the event's intro films.", None),
    'confetti': ("Confetti", "A burst when you start a game.", None),
}
STRENGTH_ON = ('grain', 'dots', 'tint', 'stone')


@dataclass(frozen=True)
class PanelRow:
    key: str                  # the knob
    title: str
    help: str
    choices: tuple            # (value, text)
    value: object
    switch: bool
    enabled: bool = True


def panel_rows(ev, knobs: dict) -> list[PanelRow]:
    """A row per knob the event lists, in KNOBS order, valued from `knobs`
    (resolve_knobs), offering only the neutral value and the event's own
    (events.knob_choices). A row left with one choice is not shown. The
    strength row is greyed unless the background is a texture."""
    out = []
    for k, spec in events.KNOBS.items():
        if k not in ev.knobs or k not in LABELS:
            continue
        vals = events.knob_choices(ev, k)
        if len(vals) < 2:
            continue
        title, help_, texts = LABELS[k]
        choices = SWITCH if texts is None else tuple((v, texts.get(v, str(v))) for v in vals)
        value = knobs.get(k, spec[0])
        out.append(PanelRow(k, title, help_, choices, value, texts is None,
                            k != 'background_strength' or knobs.get('background') in STRENGTH_ON))
    return out


def what_it_changes(ev, knobs: dict) -> str:
    """One plain line: the Looks and the knobs that are on."""
    parts = [f"Looks: {', '.join(lk['name'] for lk in ev.looks)}"]
    parts += [f"{r.title}: {dict(r.choices)[r.value]}" for r in panel_rows(ev, knobs)
              if r.value not in (False, 'none', 'off', 'default')]
    return ". ".join(parts) + "."


class Chip(QWidget):
    """A Look as colour chips: base, text, accent and partner."""

    def __init__(self, look: dict, small: bool = False):
        super().__init__()
        self.small = small
        t = look['theme']
        pal = THEMES.get(t, ('', {}))[1]
        self.colours = [pal.get('base', P['bg']), pal.get('text', P['text']),
                        look['accent'],
                        look['accent'] if look['partner'] == 'none' else look['partner']]
        self.setFixedSize(*((scaled(56), scaled(14)) if small else (scaled(112), scaled(40))))
        self.setToolTip(look['name'])

    def paintEvent(self, ev):
        pt = QPainter(self)
        pt.setRenderHint(QPainter.RenderHint.Antialiasing)
        pt.setPen(Qt.PenStyle.NoPen)
        if self.small:                       # a pill: rounded ends
            clip = QPainterPath()
            clip.addRoundedRect(QRectF(self.rect()), self.height() / 2, self.height() / 2)
            pt.setClipPath(clip)
        w = self.width() / len(self.colours)
        for i, c in enumerate(self.colours):
            pt.setBrush(QColor(c))
            pt.drawRect(QRectF(i * w, 0, w + 1, self.height()))
        if self.small:                       # an edge, so a chip on its own base still shows
            pt.setClipping(False)
            pt.setBrush(Qt.BrushStyle.NoBrush)
            pt.setPen(QColor(255, 255, 255, 60))
            r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
            pt.drawRoundedRect(r, r.height() / 2, r.height() / 2)
        pt.end()


class EventPanel(SettingsSection):
    """The shared Customise panel: rows from panel_rows. A change emits
    changed(knob, value); `load` shows values without emitting."""
    changed = pyqtSignal(str, object)

    def __init__(self):
        super().__init__('customise', "Customise", 'customise',
                         "Your own choices for this event. They save as you click.")
        self.ev = None
        self.controls: dict[str, object] = {}
        self.row_for: dict[str, SettingRow] = {}
        self._loading = False

    def load(self, ev, knobs: dict):
        self._loading = True
        for row in self.rows:
            row.hide()
            self.body.removeWidget(row)
            row.deleteLater()
        self.rows.clear()
        self.controls.clear()
        self.row_for.clear()
        self.ev = ev
        for r in panel_rows(ev, knobs):
            if r.switch:
                ctl = Switch()
                ctl.setChecked(bool(r.value))
                ctl.toggled.connect(lambda on, k=r.key: self._emit(k, on))
            else:
                ctl = SegmentedControl('pill', 32)
                for v, text in r.choices:
                    ctl.add(str(v), text)
                ctl.set_current(str(r.value), animate=False)
                ctl.changed.connect(lambda s, k=r.key, ch=r.choices: self._emit(
                    k, next(v for v, _t in ch if str(v) == s)))
            ctl.setEnabled(r.enabled)
            row = SettingRow(r.title, r.help, ctl, key=r.key)
            self.add(row)
            self.controls[r.key], self.row_for[r.key] = ctl, row
        self.setVisible(bool(self.rows))
        self._loading = False

    def _emit(self, key, value):
        if not self._loading:
            self.changed.emit(key, value)


def game_line(ev, today=None) -> str:
    """" · For <game>, out 11 December" (" · For <game>" once it is out, ""
    for a yearly event): which game the event was made for."""
    if not ev.game:
        return ""
    today = today or profile.today()
    if ev.release and ev.release > today:
        return f" · For {ev.game}, out {ev.release.day} {events.MONTHS[ev.release.month - 1]}"
    return f" · For {ev.game}"


def dates_line(ev, today=None) -> str:
    from . import seasons
    return seasons.dates_text(ev, today)


class EventPage(QWidget):
    """The event's page: crumb, name, dates, Looks, what it changes, the
    action and the Customise panel. Actions go out as `act('try'|'use'|
    'back'|'intro')`; the window applies them."""
    back = pyqtSignal()
    act = pyqtSignal(str, str)           # (event key, 'try' | 'use' | 'back' | 'intro')
    knob = pyqtSignal(str, str, object)  # (event key, knob, value)

    def __init__(self):
        super().__init__()
        self.ev = None
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(SP['3'])
        crumbs, self.crumb, self.crumb_tail = crumb_row(
            "Special events", "Back to Settings › Special events", self.back,
            G['chevron_left'])
        outer.addLayout(crumbs)
        self.title = label("", "CategoryTitle")
        outer.addWidget(self.title)
        self.dates = label("", "Muted", wrap=True)
        outer.addWidget(self.dates)
        self.chips = QHBoxLayout()
        self.chips.setSpacing(SP['2'])
        holder = QWidget()
        holder.setLayout(self.chips)
        outer.addWidget(holder)
        self.changes = label("", "Muted", wrap=True)
        outer.addWidget(self.changes)
        acts = QHBoxLayout()
        acts.setSpacing(SP['2'])
        self.btn = QPushButton()
        self.btn.setObjectName("Primary")
        self.btn.clicked.connect(self._act)
        self.btn_back = QPushButton("Back to my look")
        self.btn_back.clicked.connect(lambda: self.act.emit(self.ev.key, 'back'))
        self.btn_intro = QPushButton("Replay the intro")
        self.btn_intro.clicked.connect(lambda: self.act.emit(self.ev.key, 'intro'))
        self.state = label("", "Muted")
        for w in (self.btn, self.btn_back, self.btn_intro, self.state):
            acts.addWidget(w)
        acts.addStretch(1)
        outer.addLayout(acts)
        self.panel = EventPanel()
        self.panel.changed.connect(lambda k, v: self.knob.emit(self.ev.key, k, v))
        outer.addWidget(self.panel)
        # Snowfall (the Look's own `snow`, an appearance key): its row is the
        # Appearance card's, handed over by Settings (set_snow_row).
        self.snow_sec = SettingsSection('snow', "Snow", 'sparkles',
                                        "Falls while one of this event's Looks is worn.")
        self.snow_sec.hide()
        outer.addWidget(self.snow_sec)
        outer.addStretch(1)
        self._action = 'try'

    def set_snow_row(self, row):
        self.snow_sec.add(row)

    def load(self, ev, knobs: dict, state: str, using: bool, can_back: bool, today=None):
        """`state`: now / coming / past; `using`: one of its Looks is worn."""
        self.ev = ev
        self.crumb_tail.setText(f" › {ev.name}")
        self.title.setText(ev.name)
        self.dates.setText(dates_line(ev, today) + game_line(ev, today))
        self.snow_sec.setVisible(bool(self.snow_sec.rows)
                                 and any(lk.get('snow') is True for lk in ev.looks))
        while self.chips.count():
            w = self.chips.takeAt(0).widget()
            if w is not None:
                w.deleteLater()
        for lk in ev.looks:
            self.chips.addWidget(Chip(lk))
        self.chips.addStretch(1)
        self.changes.setText(what_it_changes(ev, knobs))
        self._action = 'try' if state == 'now' else 'use'
        self.btn.setText("Try it" if state == 'now' else "Use this look")
        self.btn.setVisible(not using and state != 'coming')
        self.state.setText("Using it" if using else "")
        self.state.setVisible(using)
        self.btn_back.setVisible(using and can_back)
        self.btn_intro.setVisible(using and intro.has_intro(ev) and intro.allowed())
        self.panel.load(ev, knobs)

    def _act(self):
        self.act.emit(self.ev.key, self._action)
