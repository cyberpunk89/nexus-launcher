"""Settings' first page: what's on, and what is worth a look."""

import os

from PyQt6.QtCore import pyqtSignal, Qt
from PyQt6.QtWidgets import QFrame, QGridLayout, QHBoxLayout, QPushButton, QVBoxLayout, QWidget

from nexus import __version__, platform
from nexus.features import has

from .common import HOME, INSTALL_BASE_DEFAULT
from .theme import _hex_ok, G, P, SP, THEMES
from . import accounts
from .settings_controls import SettingRow, SettingsSection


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


class OverviewMixin:
    """SettingsPage's Overview: the state lines and what is worth a look."""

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


# Siblings, imported last: they import this module too, and every use
# below is inside a function, so the cycle resolves at call time.
from .dash_base import ClickRow, GlyphBadge  # noqa: E402
from .details import ElideLabel  # noqa: E402
from .widgets import amp, icon_label, label, set_glyph_icon  # noqa: E402
