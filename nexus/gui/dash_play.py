"""Home's widgets about your own playing: what to play, save backups and
play time."""

import random
import time

from PyQt6.QtCore import pyqtSignal, Qt
from PyQt6.QtWidgets import (QApplication, QButtonGroup, QHBoxLayout, QProgressBar, QPushButton,
    QSizePolicy, QWidget)

from nexus import smart
from nexus.features import has
from nexus.picks import _pickable, VIBE_LABELS, vibe_pools

from .common import alive
from .fmt import fmt_hours
from .home_feed import today
from .pick_wheel import PickWheel, SEGMENTS
from .theme import G, GLYPH_H, GRAD, P, scaled, SP
from .dash_base import _visible_games, DashWidget
from .home_facts import (_iso_day, _name_of, _week_compare_scope, last_unlock, pick_note,
    save_rows, week_compare)


class PickWidget(DashWidget):
    """Pick for me (w-91, replaced Surprise me): vibe chips (only the vibes
    that have games; Any alone hides the row) and Spin, which puts a pick on
    the Stage with a "PICKED FOR YOU" kicker, so Play is one more press. The
    chip is the item's `vibe`. Without the Stage, Spin opens a game page as
    Surprise me did (MainWindow.spin)."""
    KIND, TITLE, GLYPH, GRAD, LINK = 'pick', "Pick for me", G['dice'], 'dawn', None
    spun = pyqtSignal(str)                # the vibe to spin

    def __init__(self, parent=None):
        super().__init__(parent)
        self._hub = None
        self.chips = QWidget()
        self.chips.setObjectName("PickVibes")
        self.flow = FlowLayout(self.chips, margin=0, spacing=SP['1_5'])
        self.group = QButtonGroup(self)
        self.group.setExclusive(True)
        self.body.addWidget(self.chips)
        self.body.addSpacing(SP['1'])
        self.spinner = QWidget()          # Spin and its note (not in style Today's pick)
        row = QHBoxLayout(self.spinner)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(SP['3'])
        self.btn = QPushButton("Spin")
        self.btn.setObjectName("Primary")
        self.btn.setCursor(Qt.CursorShape.PointingHandCursor)
        set_glyph_icon(self.btn, G['dice'], 16, 'on_accent', hover_role=None)
        self.btn.clicked.connect(self._spin)
        row.addWidget(self.btn, 0, Qt.AlignmentFlag.AlignVCenter)
        self.note = plain_label("", "Muted", wrap=True)
        row.addWidget(self.note, 1, Qt.AlignmentFlag.AlignVCenter)
        self.body.addWidget(self.spinner)
        from .insight_widgets import TodayBlock     # (it builds on DashWidget: late import)
        self.today = TodayBlock()         # style 'today': Game of the day (w-164)
        self.today.setVisible(False)
        self.body.addWidget(self.today)
        self.vibe = 'any'
        self.pools: dict[str, list[dict]] = {}
        self._sig = None                  # the chips drawn (the vibes that have games)
        self.wheel: PickWheel | None = None     # Wheel style (w-142): built on first use
        self._wheel_sig = None            # the pool the wheel shows

    def bind(self, hub):
        self._hub = hub
        spin = getattr(hub, 'spin', None)
        if spin is not None:
            self.spun.connect(spin)

    @staticmethod
    def pools_of(hub) -> dict[str, list[dict]]:
        get = getattr(hub, '_smart_facts', None)
        return vibe_pools(_visible_games(hub), get() if get else {}, linux=has('proton'))

    def has_content(self, hub):
        if self.options.get('style') == 'today':
            return self.today.has_content(hub)
        return bool(_pickable(_visible_games(hub)))     # cheap: asked on every layout

    def chip(self, vibe: str) -> QPushButton | None:
        return next((b for b in self.group.buttons() if b.property('vibe') == vibe), None)

    def fill(self, hub):
        today = self.options.get('style') == 'today'
        self.today.setVisible(today)
        self.spinner.setVisible(not today)
        if today:
            self.chips.setVisible(False)
            if self.wheel is not None:
                self.wheel.setVisible(False)
            self.today.render_for(hub)
            return
        self.pools = pools = self.pools_of(hub)
        vibe = self.options.get('vibe', 'any')
        self.vibe = vibe if vibe in pools else 'any'
        self._fill_wheel()
        sig = tuple(pools)
        if sig != self._sig:              # same vibes: keep the chips (and pad focus)
            self._sig = sig
            f = QApplication.focusWidget()
            had = f.property('vibe') if f is not None and self.chips.isAncestorOf(f) else None
            if had is not None:
                self.btn.setFocus(Qt.FocusReason.OtherFocusReason)   # before the chip goes
            while self.flow.count():
                w = self.flow.takeAt(0).widget()
                if w is not None:
                    self.group.removeButton(w)
                    w.hide()
                    w.deleteLater()
            for v in pools:
                c = QPushButton(VIBE_LABELS[v])
                c.setObjectName("Chip")
                c.setCheckable(True)
                c.setCursor(Qt.CursorShape.PointingHandCursor)
                c.setProperty('vibe', v)
                c.setToolTip("Any game you have installed" if v == 'any'
                             else smart.tip(f'smart:{v}'))
                c.clicked.connect(lambda _=False, v=v: self._choose(v))
                self.group.addButton(c)
                self.flow.addWidget(c)
                c.show()
            back = self.chip(had) if had is not None else None
            if back is not None:
                back.setFocus(Qt.FocusReason.OtherFocusReason)
        self.chips.setVisible(len(pools) > 1)
        for b in self.group.buttons():
            b.setChecked(b.property('vibe') == self.vibe)
        stage = getattr(getattr(hub, 'dashboard', None), 'stage', None)
        picked = stage.picked if stage is not None else None
        run = next((g for g in getattr(hub, '_games', ()) if g.get('playing')
                    or g.get('launching')), None)
        if run is not None:
            name = run.get('display_name') or run.get('slug') or ''
            # A pad can't focus a disabled button, so the note says it too.
            text = f"Spin is back when {name} closes."
            if self.btn.hasFocus():
                (self.chip(self.vibe) or self.btn).setFocus(Qt.FocusReason.OtherFocusReason)
            self.btn.setEnabled(False)
            self.btn.setToolTip(text)
            self.btn.setText("Spin")
            self.note.setText(text)
            return
        self.btn.setEnabled(bool(pools) and not (self.wheel and self.wheel.spinning))
        self.btn.setToolTip("Put a game on the Stage")
        self.btn.setText("Spin again" if picked else "Spin")
        if picked:
            text = f"On the Stage: {picked.get('display_name') or picked.get('slug')}"
            pin = stage.pin_title()
            self.note.setText(text + (f". {pin} is back when you leave Home." if pin else ''))
        else:
            self.note.setText(pick_note(self.vibe, len(pools.get(self.vibe, ()))))

    def _choose(self, vibe: str):
        """A chip: remember the vibe (the item's `vibe`) and say how many."""
        hub = self._hub
        if hub is None:
            return
        items = [dict(i) for i in hub.prefs.dashboard]
        it = next((i for i in items if i.get('id') == self.KIND), None)
        if it is None or it.get('vibe') == vibe:
            return
        with hub.dashboard._undoable():       # Customise's Undo covers it (w-159)
            it['vibe'] = vibe
            hub.prefs.dashboard = items
        hub.prefs.save()
        hub.dashboard.refresh([self.KIND])

    def _fill_wheel(self):
        """Wheel style: the wheel shows the vibe's games; Chips: no wheel."""
        if self.options.get('style') != 'wheel':
            if self.wheel is not None:
                self.wheel.setVisible(False)
            return
        if self.wheel is None:
            self.wheel = PickWheel()
            self.body.insertWidget(0, self.wheel, 0, Qt.AlignmentFlag.AlignHCenter)
        self.wheel.setVisible(True)
        pool = self.pools.get(self.vibe) or self.pools.get('any') or []
        sig = (self.vibe, tuple(g.get('slug') for g in pool[:SEGMENTS]))
        if sig != self._wheel_sig:        # a landed wheel stays until the pool moves
            self._wheel_sig = sig
            self.wheel.set_names([_name_of(g) for g in pool[:SEGMENTS]])

    def _spin(self):
        pick_for = getattr(self._hub, 'pick_for', None)
        if self.options.get('style') != 'wheel' or self.wheel is None or pick_for is None:
            self.spun.emit(self.vibe)
            return
        if self.wheel.spinning:
            return
        g = pick_for(self.vibe)           # decided first; the wheel only animates to it
        if g is None:
            return
        pool = self.pools.get(self.vibe) or self.pools.get('any') or []
        rest = [x for x in pool if x.get('slug') != g.get('slug')]
        random.shuffle(rest)
        segs = rest[:SEGMENTS - 1]
        at = random.randrange(len(segs) + 1)
        segs.insert(at, g)
        self._wheel_sig = None
        self.wheel.set_names([_name_of(x) for x in segs])
        self.btn.setEnabled(False)
        self.wheel.spin_to(at, lambda: self._landed(g))

    def _landed(self, g: dict):
        self.btn.setEnabled(True)
        hub = self._hub
        if hub is not None and getattr(hub, 'spin', None) is not None:
            hub.spin(self.vibe, g)

    def keyPressEvent(self, ev):
        """Enter on a chip or Spin (a button outside a dialog ignores it)."""
        f = QApplication.focusWidget()
        if ev.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and isinstance(f, QPushButton) \
                and (f is self.btn or self.chips.isAncestorOf(f)) and f.isEnabled():
            f.click()
            return
        super().keyPressEvent(ev)


class SaveWidget(DashWidget):
    """Your save (w-91, hidden by default): the Stage's game as numbers.
    Play time, sessions (--history's by_game), Steam achievements, the
    HowLongToBeat main story, friends who own it and the last unlock; each
    row left out when missing (save_rows). Follows the Stage (moved, a
    pick). Beside a Wide Stage it is as tall as the art (Dashboard.relayout)."""
    KIND, TITLE, GLYPH, GRAD, LINK = 'save', "Your save", G['save'], 'tide', None
    ASK_AGAIN = 300                          # s: history and last unlocks asked again

    def __init__(self, parent=None):
        super().__init__(parent)
        self._filling = False
        self._hist: dict | None = None
        self._asked = None                   # monotonic; None: never
        self._last: dict = {}                # appid -> newest unlock (None: none)
        self._ach_asked: dict = {}           # appid -> monotonic
        self._sig = None

    @staticmethod
    def game_of(hub) -> dict:
        """The Stage's game, while the Stage is shown and has one."""
        stage = getattr(getattr(hub, 'dashboard', None), 'stage', None)
        if stage is None or not stage.art.games:
            return {}
        it = next((i for i in hub.prefs.dashboard if i.get('id') == 'stage'), None)
        return {} if it is None or it.get('hidden') else stage.art.game

    def has_content(self, hub):
        return bool(self.game_of(hub).get('slug'))

    def fill(self, hub):
        if self._filling:
            return
        self._filling = True
        try:
            g = self.game_of(hub)
            now = time.monotonic()
            # Ask first: a cached answer comes back right here, inside fill,
            # and the callbacks only store while a fill runs.
            if self._hist is None or now - self._asked > self.ASK_AGAIN:
                self._asked = now
                cli_json(['--history', '--json'],
                         lambda d, _e, hub=hub: self._got_history(hub, d), 30000, ttl=60)
            appid = str(g['appid']) if g.get('source') == 'steam' and \
                str(g.get('appid') or '').isdigit() else None
            if appid and now - self._ach_asked.get(appid, -1e9) > self.ASK_AGAIN:
                self._ach_asked[appid] = now
                cli_json(['--achievements', appid, '--json'],
                         lambda d, _e, hub=hub, a=appid: self._got_unlock(hub, a, d),
                         30000, ttl=120)
            self._draw(hub, g, appid)
        finally:
            self._filling = False

    def preview_seed(self, hub):
        self._hist, self._asked = hub.sample['history'], time.monotonic()

    def _got_history(self, hub, data):
        if data is None and self._hist is not None:
            return
        self._hist = data or {}
        if not self._filling and alive(self):
            self.fill(hub)

    def _got_unlock(self, hub, appid, data):
        self._last[appid] = last_unlock(data)
        if not self._filling and alive(self):
            self.fill(hub)

    def _draw(self, hub, g: dict, appid: str | None):
        if not g.get('slug'):
            self._sig = None
            self.clear()
            return
        n = (((self._hist or {}).get('by_game') or {}).get(g['slug']) or {}).get('sessions')
        owners = FRIENDS.owners_of(g) if hub.config.get('friends_enabled') else []
        rows = save_rows(g, hub._smart_facts(), n, owners,
                         self._last.get(appid) if appid else None)
        sig = (g['slug'], repr([r if r[0] != 'owners' else
                                (r[0], [(o.get('steamid'), o.get('name'), o.get('avatar'))
                                        for o in r[1]], r[2]) for r in rows]))
        if sig == self._sig and self.body.count():
            return                           # nothing new: keep the rows
        self._sig = sig
        self.clear()
        spaced = False
        d = scaled(GLYPH_H)
        for row in rows:
            kind = row[0]
            if kind == 'big':
                self.body.addWidget(label(row[1], "DashBig"))
            elif kind == 'sub':
                self.body.addWidget(ElideLabel(row[1], "Muted"))
            elif kind == 'empty':
                self.body.addWidget(label(row[1], "Muted", wrap=True))
            elif kind == 'bar':
                if not spaced:
                    self.body.addSpacing(SP['1'])
                    spaced = True
                # As Play history's bar rows: caption, muted value, a 4 px bar.
                line = QHBoxLayout()
                cap = plain_label(row[1], "DashSub")
                cap.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
                line.addWidget(cap, 1)
                line.addWidget(label(row[2], "Muted"))
                self.body.addLayout(line)
                bar = QProgressBar()
                bar.setObjectName("CardProgress")
                bar.setTextVisible(False)
                bar.setFixedHeight(4)
                bar.setRange(0, 1000)
                bar.setValue(int(1000 * row[3]))
                bar.setToolTip(row[4])
                self.body.addWidget(bar)
            else:                            # owners, last unlock: a line with a mark
                if spaced is not None:
                    self.body.addSpacing(SP['1'])
                    spaced = None
                line = QHBoxLayout()
                line.setSpacing(SP['2'])
                if kind == 'owners':
                    line.addWidget(AvatarStack(row[1], d, 3, ring='surface'))
                    text = row[2]
                else:
                    ic = icon_label(G['trophy'], 13, P['muted'])
                    ic.setFixedWidth(d)
                    line.addWidget(ic)
                    text = row[1]
                line.addWidget(ElideLabel(text, "DashSub"), 1)
                self.body.addLayout(line)


class WeekWidget(DashWidget):
    """Your week (w-87): this week's play time, how many games and Monday to
    Sunday as bars, today bright; wide adds the week's three most played.
    Style 'number' leaves the chart out. The big charts are on Play history
    (Open). From sessions.jsonl via nexus-cli --history."""
    KIND, TITLE, GLYPH, GRAD, LINK = 'week', "Your week", G['clock'], 'dusk', 'history'

    def __init__(self, parent=None):
        super().__init__(parent)
        self._hist: dict | None = None
        self._asked = None                   # monotonic; None: never
        self._filling = False
        self._sig = None

    def fill(self, hub):
        self._filling = True
        try:
            # Ask first: a cached answer comes back right here, inside fill.
            per_ = (self._hist or {}).get('periods') or {}
            moved = bool(per_.get('today')) and per_['today'] != today().isoformat()
            if self._hist is None or moved or time.monotonic() - self._asked > 300:
                if moved:                    # midnight passed: yesterday's memo is no answer
                    cli_cache_forget(['--history', '--json'])
                self._asked = time.monotonic()
                cli_json(['--history', '--json'],
                         lambda d, e, hub=hub: self._arrived(hub, d, e), 30000, ttl=60)
            per = (self._hist or {}).get('periods') or {}
            style = self.options.get('style', 'bars')
            sig = (self.size_, style, repr(per.get('week')), per.get('today'),
                   bool((self._hist or {}).get('since')), repr(per.get('last_week')))
            if sig == self._sig and self.body.count():
                return                  # nothing changed: keep the rows (and pad focus)
            self._sig = sig
            self.clear()
            self._build(style)
        finally:
            self._filling = False

    def preview_seed(self, hub):
        self._hist, self._asked = hub.sample['history'], time.monotonic()

    def why(self, hub):
        week = (((self._hist or {}).get('periods') or {}).get('week') or {})
        mins = week.get('minutes')
        if mins is None:                     # not asked yet: the insights payload's days
            data = getattr(getattr(getattr(hub, 'dashboard', None), 'feed', None), 'data', None)
            days = (data or {}).get('days') if isinstance(data, dict) else None
            t = today()
            mins = sum(float(v or 0) for d, v in (days or {}).items()
                       if 0 <= (t - _iso_day(d, t)).days < 7) if days else 0
        return f"You played {fmt_hours(mins)} this week" if mins and mins >= 30 else ''

    def _arrived(self, hub, data, err=''):
        if data is None:
            if self._hist is not None:
                return
            data = {}                        # no history: show the empty week
        self._hist = data
        if not self._filling:
            self.fill(hub)

    def _build(self, style: str):
        hist = self._hist or {}
        per = hist.get('periods') or {}
        week = per.get('week') or {}
        games = week.get('games') or []
        wide = self.size_ == 'wide'
        if wide:
            left, right = _columns(self.body, 2)
        else:
            left = right = self.body
        _add(left, label(fmt_hours(week.get('minutes') or 0) or '0 h', "DashBig"))
        if not hist.get('since'):
            _add(left, label("Your play time shows here as you play.", "Muted", wrap=True))
            return
        n = len(games)
        _add(left, label(f"{n} game{'s' if n != 1 else ''} this week" if n
                         else "Nothing played yet this week", "Muted", wrap=True))
        last = per.get('last_week')
        if isinstance(last, dict):
            cmp_ = week_compare(week.get('minutes'), last.get('to_date'))
            if cmp_:
                lab = label(cmp_, "Muted", wrap=True)
                lab.setAccessibleDescription(_week_compare_scope(per.get('today')))
                _add(left, lab)
        if style == 'bars':
            _add(left, _day_bars(week, per.get('today') or '', 84, month=False))
        if wide and games:
            _add(right, label("Most played", "StatLabel"))
            _bar_rows(right, play_rows([], hist)['week'][:3])


# Siblings, imported last: they import this module too, and every use
# below is inside a function, so the cycle resolves at call time.
from .friends import AvatarStack, FRIENDS  # noqa: E402
from .details import ElideLabel  # noqa: E402
from .jobs import cli_cache_forget, cli_json  # noqa: E402
from .system import _add, _bar_rows, _columns, _day_bars, play_rows  # noqa: E402
from .widgets import FlowLayout, icon_label, label, plain_label, set_glyph_icon  # noqa: E402
