"""Settings, Look and feel and Special events: the appearance card, the event
cards and an event's own page."""

from datetime import date

from PyQt6.QtCore import pyqtSignal, QPointF, QRectF, Qt
from PyQt6.QtGui import QBrush, QColor, QLinearGradient, QPainter, QPen, QRadialGradient
from PyQt6.QtWidgets import QAbstractButton, QLineEdit, QPushButton, QVBoxLayout, QWidget

from nexus import events
from nexus.platform import profile

from .theme import (_hex_ok, _mix, accent_hex, accent_pair, ACCENTS, APPEARANCE_DEFAULT, CORNERS,
    G, normalize_appearance, P, pill, PRESET_KEYS, PRESETS, R_BASE, SCALES, SP, THEMES)
from . import seasons
from .settings_controls import SettingRow, SettingsSection, Switch


LOOKS_SHOWN = 5         # the built-in Looks; event Looks wait behind "Show more"
THEMES_SHOWN = 8        # the first dark themes; light, contrast and event ones behind it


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


class LookMixin:
    """SettingsPage's Look and feel and Special events."""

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


# Siblings, imported last: they import this module too, and every use
# below is inside a function, so the cycle resolves at call time.
from .widgets import (clear_layout, FlowLayout, label, SegmentedControl,  # noqa: E402
    set_glyph_icon)  # noqa: E402
