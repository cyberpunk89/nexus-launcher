"""Settings › Playing › Base launch profile (w-186, Option B2): the switches
every game starts from, as the game page's tiles (LaunchPanel with
scope='base'), beside This PC (what the tiles are gated on, the launch tools
and corrections), new games, the games that use the base and protongen.

The base is the CLI's (DATA_DIR/launch_base.json), never config.toml: this
page writes nothing itself. An edit waits SAVE_MS for the next one, then
goes out as one job (--base-perf, --base-edit or --set-base) through
`request`, like Settings' other CLI jobs; one at a time, so two saves never
race. The window hands back each finished job (`job_done`) and the page
reads --base-profile --json again. Linux only (features 'launch_profiles')."""

import shutil
from datetime import datetime

from PyQt6.QtCore import pyqtSignal, QProcess, Qt, QTimer
from PyQt6.QtGui import QGuiApplication
from PyQt6.QtWidgets import (QBoxLayout, QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit,
    QPushButton, QVBoxLayout, QWidget)

from nexus import launchtiles

from .theme import G, SP

SAVE_MS = 600                 # an edit waits this long for the next before it's saved
STUCK_MS = 120000             # a save the window never answered stops holding the next
TWO_COLUMNS_FROM = 900        # narrower: This PC and the rest go under the tiles
SIDE_W = 360
TOOLS = (('gamescope', "gamescope"), ('mangohud', "MangoHud"), ('lsfg', "lsfg-vk"),
         ('game-performance', "game-performance"), ('gamemoderun', "GameMode"),
         ('vkbasalt', "vkBasalt"), ('strangle', "strangle"))
_ALWAYS_LISTED = {'gamescope', 'mangohud', 'lsfg', 'game-performance', 'vkbasalt', 'strangle'}
GPU_GENS = (('rdna1', "RDNA 1"), ('rdna2', "RDNA 2"), ('rdna3', "RDNA 3"), ('rdna4', "RDNA 4"),
            ('gtx', "NVIDIA GTX"), ('rtx', "NVIDIA RTX"), ('arc', "Intel Arc"))


# ---- pure ----------------------------------------------------------------------

def panel_info(data: dict) -> dict:
    """--base-profile --json as the LaunchPanel's info."""
    prof = dict(data.get('profile') or {})
    return {'profile': prof, 'perf': perf_of(prof), 'lsfg': None,
            'launch_options': data.get('launch_options') or '',
            'this_pc': data.get('this_pc') or {}, 'game_facts': None,
            'tiles': data.get('tiles') or [],
            'base': {'counts': data.get('counts') or {}}}


def saved_text(counts: dict | None) -> str:
    c = counts or {}
    n = int(c.get('reach', c.get('follow')) or 0)          # reach: Steam games too (w-240)
    if not n:
        return "Saved · no game follows it yet"
    return f"Saved · reaches {n} game{'s' * (n != 1)} at {'their' if n != 1 else 'its'} " \
           "next launch"


def steam_count_text(counts: dict | None) -> str:
    n = int((counts or {}).get('steam') or 0)
    return f"Steam games: {n} follow" if n else "Steam games: none follow yet"


def counts_text(counts: dict | None) -> str:
    c = counts or {}
    return (f"{int(c.get('follow') or 0)} follow · {int(c.get('own_changes') or 0)} own "
            f"changes · {int(c.get('not_following') or 0)} not following")


def override_args(key: str, value: str | None) -> list[str]:
    """A This PC correction; None goes back to what was detected."""
    return ['--this-pc-set', f"{key}={value or 'auto'}"]


def new_games_args(on: bool) -> list[str]:
    return ['--base-new-games', 'on' if on else 'off']


def install_command(pkg: str) -> str:
    """The line to install a launch tool here, for "Copy install command"."""
    for tool, line in (('pacman', "sudo pacman -S --needed {}"),
                       ('apt-get', "sudo apt install {}"), ('dnf', "sudo dnf install {}"),
                       ('zypper', "sudo zypper install {}")):
        if shutil.which(tool):
            return line.format(pkg)
    return f"{pkg} (install it with your distro's package manager)"


def base_chips(tiles: list[dict], n: int = 2) -> tuple[list[str], int, list[str]]:
    """The base's switches that are on, as chips: (the first `n`, how many
    more, all of them). Install's "Use my base profile" and the preview."""
    every = []
    for cat in tiles or []:
        for t in cat.get('tiles') or []:
            if t.get('on') and t.get('owner') == 'base' and t.get('state') != 'hidden':
                every.append(_UPSCALER_TEXT.get(t.get('value'), t['label'])
                             if t['key'] == 'upscaling' else t['label'])
    return every[:n], max(0, len(every) - n), every


def chip_label(text: str, tip: str = '') -> QLabel:
    """One of the base's switches as a chip that keeps its whole word."""
    chip = _text(text, "TileBadge")
    chip.setProperty('kind', 'base')
    chip.setToolTip(tip)
    chip.setMinimumWidth(chip.fontMetrics().horizontalAdvance(text) + 2 * SP['2'] + 2)
    return chip


def imported_text(imported: dict, prof: dict) -> str:
    at = imported.get('at') or ''
    try:
        d = datetime.fromisoformat(at)
        when = f" on {d.day} {d:%b}"
    except ValueError:
        when = ''
    n = len(prof.get('env') or []) + len(launchtiles._segments(prof.get('wrappers')))
    return (f"Imported from protongen defaults{when}: {n} setting{'s' * (n != 1)}. "
            "Review them below.")


def _gen_text(gen: str | None) -> str:
    return dict(GPU_GENS).get(gen or '', "unknown")


# ---- Steam games (w-242) ------------------------------------------------------------

STEAM_STATE_TEXT = {
    'on': "On: Steam starts it with the base profile",
    'pending-on': "Waiting for Steam to close, then it turns on",
    'pending-off': "Waiting for Steam to close, then it turns off",
    'hand-edited': "You edited the Steam line yourself, so Nexus left it alone",
    'off': "Off: Steam starts it with its own options"}
STEAM_FLUSH_TITLE = "Write Steam launch options"


def _upfirst(text: str) -> str:
    return text[:1].upper() + text[1:]


def steam_row_model(info: dict) -> dict:
    """--steam-base-status APPID --json as the game page's row: {switch (show
    it), on, status, reason, suggestion, line, left_out}. A game the base
    can't go to shows its reason and no switch; one that already follows
    keeps the switch so it can be turned off."""
    el = info.get('eligible') or {}
    follow = bool(info.get('follow'))
    st = info.get('state') or 'off'
    refused = not el.get('ok', True) and not follow
    left = [str(x).split(':', 1)[-1] for x in info.get('skipped') or []]
    return {'switch': not refused, 'on': follow and st != 'pending-off',
            'status': '' if refused else STEAM_STATE_TEXT.get(st, ''),
            'reason': (_upfirst((el.get('text') or '').strip()) if refused else ''),
            'suggestion': (el.get('suggestion') or '') if refused else '',
            'line': (info.get('line') or '') if follow else '',
            'left_out': left if follow else []}


def steam_toggle_jobs(appid: str, on: bool, steam_up: bool) -> list[tuple[list, str, bool]]:
    """What the switch sends: the change (the CLI records it as pending while
    Steam runs), then, with Steam up, the write behind the Steam gate so it
    goes out by itself when Steam closes."""
    jobs = [(['--steam-base', str(appid), 'on' if on else 'off'],
             "Base profile for Steam" if on else "Taking the base profile off Steam", False)]
    if steam_up:
        jobs.append((['--steam-base-flush'], STEAM_FLUSH_TITLE, True))
    return jobs


def steam_chooser_rows(games: list[dict]) -> list[tuple]:
    """TickList rows for --steam-base-status all: games the base can go to
    (or already follows), ticked when they follow or have no Steam options of
    their own; a game with its own says its line wins."""
    rows = []
    for g in games:
        follow = bool(g.get('follow')) and g.get('state') != 'pending-off'
        if not follow and not (g.get('eligible') or {}).get('ok'):
            continue
        text = g['name'] + ("  ·  Your Steam options win" if g.get('own') and not follow else '')
        pend_off = g.get('state') == 'pending-off'          # the user's own pending off stays
        rows.append((str(g['appid']), text, follow or (not g.get('own') and not pend_off), ''))
    return rows


def steam_chooser_args(games: list[dict], ticked) -> list[tuple[list, str]]:
    """One on and one off for what changed, as the CLI takes them."""
    ticked = set(ticked)
    now = {str(g['appid']) for g in games
           if g.get('follow') and g.get('state') != 'pending-off'}
    out = []
    for ids, word in ((sorted(ticked - now, key=int), 'on'), (sorted(now - ticked, key=int), 'off')):
        if ids:
            out.append((['--steam-base', ','.join(ids), word],
                        f"Steam games {'follow' if word == 'on' else 'stop following'} "
                        "the base profile"))
    return out


class SteamBaseRow(QWidget):
    """The game page's "Use my base profile" row for an installed Steam game:
    a switch, what state it is in, and the line Steam starts it with. A game
    the base can't go to shows why (and the Proton GE suggestion for
    anti-cheat) instead of the switch. Hidden until the CLI has answered, and
    wherever there is no launch_profiles (the Windows edition)."""
    job = pyqtSignal(list, str, bool)          # args, title, needs Steam closed
    changed = pyqtSignal()                      # shown or hidden

    def __init__(self):
        super().__init__()
        self.appid = ''
        self.model: dict = {}
        self._loading = False
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(SP['1_5'])
        top = QHBoxLayout()
        texts = QVBoxLayout()
        texts.setSpacing(SP['0_5'])
        texts.addWidget(_text("Use my base profile", "RowTitle", wrap=True))
        self.status = _text("", "Muted", wrap=True)
        texts.addWidget(self.status)
        top.addLayout(texts, 1)
        self.switch = Switch("Use my base profile")
        self.switch.toggled.connect(self._toggled)
        top.addWidget(self.switch, 0, Qt.AlignmentFlag.AlignTop)
        lay.addLayout(top)
        self.reason = _text("", "LaunchHint", wrap=True)
        lay.addWidget(self.reason)
        self.suggestion = _text("", "LaunchHint", wrap=True)
        lay.addWidget(self.suggestion)
        self.left_out = _text("", "LaunchHint", wrap=True)
        lay.addWidget(self.left_out)
        self.line_box = QWidget()
        ll = QVBoxLayout(self.line_box)
        ll.setContentsMargins(0, 0, 0, 0)
        ll.setSpacing(SP['1_5'])
        ll.addWidget(_text("Steam starts it with", "StatLabel"))
        row = QHBoxLayout()
        self.line = QLineEdit()
        self.line.setReadOnly(True)
        row.addWidget(self.line, 1)
        self.btn_copy = QPushButton("Copy")
        self.btn_copy.setToolTip("Copy the options the game starts with")
        self.btn_copy.clicked.connect(lambda: QGuiApplication.clipboard().setText(
            self.line.text()))
        row.addWidget(self.btn_copy)
        ll.addLayout(row)
        lay.addWidget(self.line_box)
        self.clear()

    def clear(self):
        self.appid, self.model = '', {}
        self.switch.setEnabled(True)
        was = not self.isHidden()
        self.setVisible(False)
        if was:
            self.changed.emit()

    def load(self, appid):
        """Ask the CLI about this game (never cached: a change is on disk)."""
        self.clear()
        self.appid = str(appid)
        self.refresh()

    def refresh(self):
        if not self.appid:
            return
        want = self.appid
        cli_json(['--steam-base-status', want, '--json'],
                 lambda info, _err, w=want: self._got(w, info), 60000, ttl=0)

    def _got(self, appid, info):
        if appid != self.appid or not isinstance(info, dict):
            return
        try:
            self.fill(info)
        except RuntimeError:                   # the page went away
            pass

    def fill(self, info: dict):
        m = self.model = steam_row_model(info)
        self._loading = True
        try:
            self.switch.setChecked(m['on'])
        finally:
            self._loading = False
        self.switch.setEnabled(True)               # this game's job is over: ask again
        self.switch.setVisible(m['switch'])
        for lab, text in ((self.status, m['status']), (self.reason, m['reason']),
                          (self.suggestion, m['suggestion']),
                          (self.left_out, "Left out of the line: " + ", ".join(m['left_out'])
                           if m['left_out'] else '')):
            lab.setText(text)
            lab.setVisible(bool(text))
        self.line.setText(m['line'])
        self.line.setCursorPosition(0)
        self.line_box.setVisible(bool(m['line']))
        was = not self.isHidden()
        self.setVisible(True)
        if not was:
            self.changed.emit()

    def summary(self) -> str:
        return "Base profile" if self.model.get('on') else ''

    def _toggled(self, on: bool):
        if self._loading or not self.appid:
            return
        self.switch.setEnabled(False)       # one change at a time: fill() lets go when it is read
        self.status.setText(STEAM_STATE_TEXT['pending-on' if on else 'pending-off']
                            if steam_running() else "Saving…")
        for args, title, steam in steam_toggle_jobs(self.appid, on, steam_running()):
            self.job.emit(args, title, steam)


class SteamChooser(QWidget):
    """"Choose Steam games…": a page in place inside the base profile page,
    a tick per Steam game the base can go to. Save sends one on and one off."""
    back = pyqtSignal()
    save = pyqtSignal(list)                    # [(args, title)]: one CLI job each

    def __init__(self):
        super().__init__()
        self.games: list[dict] = []
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(SP['3'])
        self.btn_back = QPushButton("‹ Base profile")
        self.btn_back.setObjectName("Ghost")
        self.btn_back.clicked.connect(self.back)
        head = QHBoxLayout()
        head.addWidget(self.btn_back)
        head.addStretch(1)
        lay.addLayout(head)
        lay.addWidget(_text("Steam games that follow the base profile", "CategoryTitle",
                            wrap=True))
        lay.addWidget(_text("Steam starts a ticked game with the base profile's options. A "
                            "game with Steam options of its own keeps them, and your line "
                            "wins where they overlap. Steam's Proton choice is left alone.",
                            "Muted", wrap=True))
        self.note = _text("Looking at your Steam library…", "LaunchHint", wrap=True)
        lay.addWidget(self.note)
        self.ticks = TickList("All Steam games")
        self.ticks.FOLD_AT = 10 ** 6            # a long list scrolls with the page
        self.ticks.changed.connect(self._sync)
        lay.addWidget(self.ticks)
        bar = QHBoxLayout()
        self.btn_save = QPushButton("Save")
        self.btn_save.setObjectName("LaunchStrong")
        self.btn_save.clicked.connect(self._save)
        bar.addWidget(self.btn_save)
        self.btn_cancel = QPushButton("Cancel")
        self.btn_cancel.setObjectName("Ghost")
        self.btn_cancel.clicked.connect(self.back)
        bar.addWidget(self.btn_cancel)
        bar.addStretch(1)
        lay.addLayout(bar)
        lay.addStretch(1)
        self.btn_save.setEnabled(False)

    def open(self):
        self.games = []
        self.ticks.set_rows([])
        self.btn_save.setEnabled(False)
        self.note.setText("Looking at your Steam library…")
        self.note.setVisible(True)
        cli_json(['--steam-base-status', 'all', '--json'], self._got, 120000, ttl=0)

    def _got(self, data, err):
        if not isinstance(data, dict):
            self.note.setText(f"Couldn't read your Steam library: {err or 'no answer'}")
            return
        self.set_games(data.get('games') or [])

    def set_games(self, games: list[dict]):
        self.games = games
        rows = steam_chooser_rows(games)
        self.ticks.set_rows(rows)
        self.note.setText('' if rows else "No installed Steam game can follow the base "
                                          "profile yet.")
        self.note.setVisible(not rows)
        self._sync()

    def _sync(self):
        n = sum(len(args[1].split(',')) for args, _t in
                steam_chooser_args(self.games, self.ticks.ticked()))
        self.btn_save.setText(f"Save · {n} change{'s' * (n != 1)}" if n else "Save")
        self.btn_save.setEnabled(n > 0)

    def _save(self):
        jobs = steam_chooser_args(self.games, self.ticks.ticked())
        if jobs:
            self.save.emit(jobs)
        self.back.emit()

    def default_focus(self) -> QWidget:
        return self.btn_back


# ---- the page ---------------------------------------------------------------------

def _card() -> tuple[QFrame, QVBoxLayout]:
    f = QFrame()
    f.setObjectName("Card")
    lay = QVBoxLayout(f)
    lay.setContentsMargins(SP['4'], SP['3'], SP['4'], SP['3'])
    lay.setSpacing(SP['2'])
    return f, lay


def _text(text: str, name: str, wrap: bool = False) -> QLabel:
    lab = QLabel(text)
    lab.setObjectName(name)
    lab.setWordWrap(wrap)
    return lab


class BaseProfilePage(QWidget):
    """The page. `request` is Settings' (args, title, steam, kind); `back`
    is the "Playing" crumb."""
    request = pyqtSignal(list, str, bool, str)
    back = pyqtSignal()

    def __init__(self, load: bool = True):
        super().__init__()
        self.data: dict = {}
        # Every job this page sent and the window hasn't answered yet (argv,
        # serial): only these come back through job_done (owns_base_job).
        self._owned: list[tuple[tuple, int]] = []
        self._seq = 0
        self._inflight: list[tuple] = []         # profile saves on their way: one at a time
        self._again: list[tuple] = []            # a job identical to one still queued
        self._batches: list[dict] = []           # what each flush sent, to undo on failure
        self._failures: list[tuple[int, str]] = []
        self._loading = False
        self._save_timer = QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.setInterval(SAVE_MS)
        self._save_timer.timeout.connect(self.flush)
        self._stuck = QTimer(self)
        self._stuck.setSingleShot(True)
        self._stuck.setInterval(STUCK_MS)
        self._stuck.timeout.connect(self._unstick)
        root = QVBoxLayout(self)                 # the page, or the Steam chooser in its place
        root.setContentsMargins(0, 0, 0, 0)
        self.main = QWidget()
        root.addWidget(self.main)
        outer = QVBoxLayout(self.main)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(SP['3'])

        crumbs = QHBoxLayout()
        crumbs.setSpacing(0)
        self.crumb = QPushButton("Playing")
        self.crumb.setObjectName("LaunchLinkMuted")
        self.crumb.setToolTip("Back to Settings › Playing")
        self.crumb.clicked.connect(self.back)
        crumbs.addWidget(self.crumb)
        crumbs.addWidget(_text("› Base launch profile", "LaunchHint"))
        crumbs.addStretch(1)
        outer.addLayout(crumbs)
        head = QHBoxLayout()
        head.setSpacing(SP['3'])
        head.addWidget(_text("Base launch profile", "CategoryTitle"))
        head.addStretch(1)
        self.saved = _text("", "SavedNote")
        head.addWidget(self.saved, 0, Qt.AlignmentFlag.AlignBottom)
        outer.addLayout(head)
        outer.addWidget(_text("The switches every game starts from. A game can change any tile "
                              "on its own page; what it doesn't change follows this page.",
                              "Muted", wrap=True))

        self.imported = QFrame()
        self.imported.setObjectName("SuggestStrip")
        il = QHBoxLayout(self.imported)
        il.setContentsMargins(SP['3'], SP['1_5'], SP['2'], SP['1_5'])
        self.imported_text = _text("", "LaunchState", wrap=True)
        il.addWidget(self.imported_text, 1)
        self.btn_got_it = QPushButton("Got it")
        self.btn_got_it.setObjectName("LaunchLinkStrong")
        self.btn_got_it.clicked.connect(self._got_it)
        il.addWidget(self.btn_got_it)
        outer.addWidget(self.imported)
        self.imported.setVisible(False)

        self.panel = LaunchPanel('base')
        self.panel.changed.connect(self._edited)
        self.panel.run_now.connect(self._run_now)
        self.panel.copy_wanted.connect(self._copy)
        outer.addWidget(self.panel.sugg)              # the strip spans both columns

        self.cols = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        self.cols.setSpacing(SP['6'])
        self.cols.addWidget(self.panel, 1)
        self.side = QWidget()
        side = QVBoxLayout(self.side)
        side.setContentsMargins(0, 0, 0, 0)
        side.setSpacing(SP['3'])
        side.addWidget(self._this_pc_card())
        side.addWidget(self._new_games_card())
        side.addWidget(self._games_card())
        side.addWidget(self._protongen_card())
        side.addStretch(1)
        self.side.setFixedWidth(SIDE_W)
        self.cols.addWidget(self.side, 0, Qt.AlignmentFlag.AlignTop)
        outer.addLayout(self.cols)
        outer.addStretch(1)
        self.chooser = SteamChooser()
        self.chooser.back.connect(self.close_chooser)
        self.chooser.save.connect(self._send_steam)
        root.addWidget(self.chooser)
        self.chooser.setVisible(False)
        self._narrow = False
        if load:
            self.load()

    # ---- the right column ----
    def _this_pc_card(self) -> QFrame:
        card, lay = _card()
        top = QHBoxLayout()
        top.addWidget(_text("This PC", "SuggestTitle"))
        top.addStretch(1)
        top.addWidget(_text("Checked at start", "LaunchHint"))
        lay.addLayout(top)
        lay.addWidget(_text("What the tiles are gated on. Nothing this PC can't run is shown.",
                            "LaunchHint", wrap=True))
        grid = QGridLayout()
        grid.setHorizontalSpacing(SP['4'])
        grid.setVerticalSpacing(SP['1'])
        self.facts: dict[str, QLabel] = {}
        for i, name in enumerate(("GPU", "Display", "Session", "Kernel")):
            grid.addWidget(_text(name, "WhyKey"), i, 0)
            self.facts[name] = _text("", "LaunchState", wrap=True)
            grid.addWidget(self.facts[name], i, 1)
        grid.setColumnStretch(1, 1)
        lay.addLayout(grid)
        lay.addWidget(_kicker("Tools"))
        self.tools_box = QVBoxLayout()
        self.tools_box.setSpacing(SP['0_5'])
        lay.addLayout(self.tools_box)
        self.tool_copy: dict[str, QPushButton] = {}

        body = QWidget()
        bl = QGridLayout(body)
        bl.setContentsMargins(0, 0, 0, 0)
        bl.setHorizontalSpacing(SP['3'])
        bl.setVerticalSpacing(SP['2'])
        self.ov_hdr = NoWheelCombo()
        self.ov_hdr.activated.connect(self._hdr_picked)
        self.ov_gpu = NoWheelCombo()
        self.ov_gpu.activated.connect(self._gpu_picked)
        for i, (name, combo) in enumerate((("HDR display", self.ov_hdr), ("GPU", self.ov_gpu))):
            bl.addWidget(_text(name, "WhyKey"), i, 0)
            bl.addWidget(combo, i, 1)
        note = _text("A correction hides or shows tiles the same way a detection would.",
                     "LaunchHint", wrap=True)
        bl.addWidget(note, 2, 0, 1, 2)
        bl.setColumnStretch(1, 1)
        self.ov = Disclosure('settings-base-thispc', "Detected something wrong?", G['tune'], body)
        lay.addWidget(self.ov)
        return card

    def _new_games_card(self) -> QFrame:
        card, lay = _card()
        top = QHBoxLayout()
        texts = QVBoxLayout()
        texts.setSpacing(SP['0_5'])
        texts.addWidget(_text("New games start from the base profile", "RowTitle", wrap=True))
        texts.addWidget(_text("Untick it on the Install page for a plain launch", "Muted",
                              wrap=True))
        top.addLayout(texts, 1)
        self.new_games = Switch("New games start from the base profile")
        self.new_games.toggled.connect(self._new_games_toggled)
        top.addWidget(self.new_games, 0, Qt.AlignmentFlag.AlignTop)
        lay.addLayout(top)
        # What the Install page shows (a picture of it, not a control).
        inset = QFrame()
        inset.setObjectName("SuggestStrip")
        il = QVBoxLayout(inset)
        il.setContentsMargins(SP['2_5'], SP['2'], SP['2_5'], SP['2'])
        il.setSpacing(SP['1'])
        h = QHBoxLayout()
        h.addWidget(_kicker("Install page"))
        h.addStretch(1)
        h.addWidget(_text("Options", "LaunchHint"))
        il.addLayout(h)
        row = QHBoxLayout()
        row.setSpacing(SP['1_5'])
        row.addWidget(_text("✓", "BaseToolOk"))
        name = _text("Use my base profile", "LaunchState")
        name.setMinimumWidth(name.sizeHint().width())
        row.addWidget(name)
        row.addStretch(1)
        self.inset_chips = QHBoxLayout()
        self.inset_chips.setSpacing(SP['1'])
        row.addLayout(self.inset_chips)
        il.addLayout(row)
        il.addWidget(_text("Unticked: the game starts plain.", "LaunchHint"))
        lay.addWidget(inset)
        return card

    def _games_card(self) -> QFrame:
        card, lay = _card()
        lay.addWidget(_text("Games using the base", "SuggestTitle"))
        self.counts_box = QWidget()
        cl = QHBoxLayout(self.counts_box)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.setSpacing(SP['5'])
        stats = []
        for word in ("follow it", "with their own changes", "not following"):
            col = QVBoxLayout()
            col.setSpacing(0)
            n = _text("0", "CatStatValue")
            col.addWidget(n)
            col.addWidget(_text(word, "CatStatLabel"))
            cl.addLayout(col)
            stats.append(n)
        cl.addStretch(1)
        self.n_follow, self.n_own, self.n_plain = stats
        lay.addWidget(self.counts_box)
        steam = QHBoxLayout()
        self.steam_line = _text("", "LaunchState", wrap=True)
        steam.addWidget(self.steam_line, 1)
        self.btn_choose = QPushButton("Choose Steam games…")
        self.btn_choose.setObjectName("Ghost")
        self.btn_choose.clicked.connect(self.open_chooser)
        steam.addWidget(self.btn_choose, 0, Qt.AlignmentFlag.AlignVCenter)
        self.steam_box = QWidget()
        self.steam_box.setLayout(steam)
        steam.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.steam_box)
        row = QHBoxLayout()
        self.btn_apply_all = QPushButton("Apply base to all games…")
        self.btn_apply_all.setObjectName("LaunchOutline")
        self.btn_apply_all.clicked.connect(self._apply_all)
        row.addWidget(self.btn_apply_all)
        row.addStretch(1)
        lay.addLayout(row)
        lay.addWidget(_text("Asks first. Keeps the options a game set itself.", "LaunchHint",
                            wrap=True))
        return card

    def _protongen_card(self) -> QFrame:
        card, lay = _card()
        row = QHBoxLayout()
        texts = QVBoxLayout()
        texts.setSpacing(SP['0_5'])
        texts.addWidget(_text("protongen", "RowTitle"))
        texts.addWidget(_text("Its Bench starts from this base, read-only there", "Muted",
                              wrap=True))
        row.addLayout(texts, 1)
        self.btn_protongen = QPushButton("Open protongen")
        self.btn_protongen.setObjectName("LaunchOutline")
        self.btn_protongen.clicked.connect(self._open_protongen)
        row.addWidget(self.btn_protongen, 0, Qt.AlignmentFlag.AlignVCenter)
        lay.addLayout(row)
        return card

    # ---- data ----
    def load(self):
        cli_json(['--base-profile', '--json'], self._loaded, 60000)

    def _loaded(self, data, err):
        if data is None:
            self.saved.setText(f"Couldn't read the base profile: {err or 'no answer'}")
            return
        self.set_data(data)

    def set_data(self, data: dict):
        self.data = data or {}
        self._loading = True
        try:
            self._fill()
        finally:
            self._loading = False

    def _fill(self):
        d = self.data
        self.panel.set_info('', panel_info(d), keep_edits=True)
        imp = d.get('imported') or {}
        self.imported.setVisible(bool(imp) and not imp.get('seen'))
        if imp:
            self.imported_text.setText(imported_text(imp, d.get('profile') or {}))
        self._show_saved()
        pc = d.get('this_pc') or {}
        self._fill_pc(pc)
        self.new_games.setChecked(bool(d.get('new_games', True)))
        clear_layout(self.inset_chips)
        shown, more, every = base_chips(d.get("tiles") or [], 1)     # a narrow card
        for text in shown + ([f"+{more}"] if more else []):
            self.inset_chips.addWidget(chip_label(text, ", ".join(every)))
        c = d.get('counts') or {}
        for lab, key in ((self.n_follow, 'follow'), (self.n_own, 'own_changes'),
                         (self.n_plain, 'not_following')):
            lab.setText(str(int(c.get(key) or 0)))
        self.steam_line.setText(steam_count_text(c))
        self.counts_box.setAccessibleName(counts_text(c))
        self.counts_box.setToolTip(counts_text(c))

    def _fill_pc(self, pc: dict):
        mode = screen_mode()
        size = (f" · {mode['w']}×{mode['h']}" + (f" {mode['r']} Hz" if mode.get('r') else '')
                if mode.get('w') else '')
        self.facts["GPU"].setText(gpu_text(pc))
        self.facts["Display"].setText(("HDR on" if pc.get('hdr') else "No HDR") + size)
        self.facts["Session"].setText(("Wayland" if pc.get('wayland') else "X11") + (
            " · niri" if pc.get('niri') else " · KDE" if pc.get('kde') else ''))
        self.facts["Kernel"].setText("ntsync available" if pc.get('ntsync') else "No ntsync")
        clear_layout(self.tools_box)
        self.tool_copy = {}
        tools, pkgs = pc.get('tools') or {}, pc.get('pkg') or {}
        for key, name in TOOLS:
            ok = bool(tools.get(key))
            if not ok and key not in _ALWAYS_LISTED:
                continue
            row = QHBoxLayout()
            row.setSpacing(SP['2'])
            mark = _text("✓" if ok else "—", "BaseToolOk" if ok else "LaunchHint")
            mark.setFixedWidth(SP['4'])
            row.addWidget(mark)
            row.addWidget(_text(name, "LaunchState" if ok else "LaunchHint"))
            row.addStretch(1)
            if not ok:
                b = QPushButton("Copy install command")
                b.setObjectName("LaunchLink")
                pkg = pkgs.get(key) or key
                b.setToolTip(install_command(pkg))
                b.clicked.connect(lambda _=False, p=pkg, w=b: self._copy_install(p, w))
                row.addWidget(b)
                self.tool_copy[key] = b
            holder = QWidget()
            holder.setLayout(row)
            row.setContentsMargins(0, 0, 0, 0)
            self.tools_box.addWidget(holder)
        det = pc.get('detected') or {}
        ov = pc.get('overrides') or {}
        self.ov_hdr.clear()
        self.ov_hdr.addItem(f"Detected ({'on' if det.get('hdr') else 'off'})", None)
        self.ov_hdr.addItem("On", 'on')
        self.ov_hdr.addItem("Off", 'off')
        if 'hdr' in ov:
            self.ov_hdr.setCurrentIndex(self.ov_hdr.findData('on' if ov['hdr'] else 'off'))
        self.ov_gpu.clear()
        self.ov_gpu.addItem(f"Detected ({_gen_text(det.get('gen'))})", None)
        for gen, text in GPU_GENS:
            self.ov_gpu.addItem(text, gen)
        if ov.get('gpu_gen'):
            self.ov_gpu.setCurrentIndex(max(0, self.ov_gpu.findData(ov['gpu_gen'])))

    @property
    def _failed(self) -> str:
        return self._failures[-1][1] if self._failures else ''

    def _show_saved(self, text: str | None = None):
        if text is None:
            text = (f"Couldn't save: {self._failed}" if self._failed else
                    "Saving…" if self.panel.count() or self._inflight else
                    saved_text(self.data.get('counts')))
        self.saved.setText(text)

    # ---- saving ----
    def owns_base_job(self, argv: list) -> bool:
        """Whether this page sent that job (the window routes only those)."""
        key = tuple(argv)
        return any(k == key for k, _s in self._owned)

    def _send(self, args: list, title: str, steam: bool = False, save: bool = False):
        """One job through Settings' `request`. `save`: it writes the profile,
        and the next autosave waits for it. One identical to a job still
        queued would be dropped by the window as a duplicate: it waits for
        that one instead and goes after it."""
        key = tuple(args)
        if self.owns_base_job(args):
            self._again.append((list(args), title, steam, save))
            return
        self._seq += 1
        self._owned.append((key, self._seq))
        if save:
            self._inflight.append(key)
        self._stuck.start()
        self.request.emit(list(args), title, steam, 'task')

    def _edited(self):
        if self._loading:
            return
        self._show_saved()
        self._save_timer.start()

    def flush(self, force: bool = False) -> bool:
        """Send what's pending: one job per kind of edit, then show it as
        saved. While an earlier save is on its way, wait for it (`force`:
        not on quit). True when something went out."""
        self._save_timer.stop()
        if (self._inflight and not force) or not self.panel.count():
            return False
        ops = self.panel.ops('', False)
        if not ops:
            return False
        batch = {'info': self.panel.info, 'edits': dict(self.panel.edits),
                 'specs': dict(self.panel.specs), 'keys': set()}
        for args, title, steam in ops:
            batch['keys'].add(tuple(args))
            self._send(args, title, steam, save=True)
        self._batches.append(batch)
        self.panel.settle()
        self._show_saved()
        return True

    def _run_now(self, args: list, title: str):
        """A whole line pasted, or an Add on the base: at once (it asked)."""
        self._send(args, title, save=True)
        self._show_saved()

    def _restore(self, key: tuple):
        """A save failed: its edits wait again, over the profile as it was,
        so the tiles keep showing them (newer edits win)."""
        batch = next((b for b in self._batches if key in b['keys']), None)
        if batch is None:
            return
        self._batches.remove(batch)
        p = self.panel
        p.info = batch['info']
        p.edits = {**batch['edits'], **p.edits}
        p.specs = {**batch['specs'], **p.specs}
        p._refresh()
        if p.page is not None:
            p.page.fill()

    def job_done(self, argv: list, ok: bool, detail: str = ''):
        """The window: one of this page's jobs finished."""
        key = tuple(argv)
        mine = next(((k, s) for k, s in self._owned if k == key), None)
        if mine is not None:
            self._owned.remove(mine)
        if key in self._inflight:
            self._inflight.remove(key)
        seq = mine[1] if mine is not None else self._seq
        if ok:                            # a later success outdates earlier failures
            self._failures = [(s, d) for s, d in self._failures if s > seq]
            for b in self._batches:
                b['keys'].discard(key)
            self._batches = [b for b in self._batches if b['keys']]
        else:
            self._failures.append((seq, (detail or "see the log").rstrip('.')))
            self._restore(key)
        for item in list(self._again):    # a duplicate held back can go now
            if not self.owns_base_job(item[0]):
                self._again.remove(item)
                self._send(*item)
        if self._inflight:
            return
        if ok and self.panel.count():
            self.flush()
        if self._owned:
            self._show_saved()
            return
        self._stuck.stop()
        self._show_saved()
        self.load()

    def _unstick(self):
        """Nothing came back for STUCK_MS: stop waiting and read the truth."""
        self._owned, self._inflight, self._again, self._batches = [], [], [], []
        if self.panel.count():
            self.flush()
        self.load()

    # ---- actions ----
    def _got_it(self):
        self.imported.setVisible(False)
        self._send(['--base-seen'], "Noting the imported base profile")

    def _new_games_toggled(self, on: bool):
        if not self._loading:
            self._send(new_games_args(on), "New games: " + ("base profile" if on else "plain"))

    def _hdr_picked(self, _i: int):
        self._send(override_args('hdr', self.ov_hdr.currentData()), "Correcting This PC")

    def _gpu_picked(self, _i: int):
        self._send(override_args('gpu_gen', self.ov_gpu.currentData()), "Correcting This PC")

    def _apply_all(self):
        n = sum(st == 'plain' for st in (self.data.get('games') or {}).values())
        ask(self, "Apply the base to all games?",
            (f"{n} game{'s' * (n != 1)} without options of {'their' if n != 1 else 'its'} own "
             "start following the base profile" if n else
             "No game is left to start following the base profile")
            + ", and every game that follows it gets it in launch.sh, Steam and Heroic now. "
            "Games with launch options of their own, set in Nexus, Steam or Heroic, keep "
            "them. Steam has to be closed.",
            "Apply to all", self._send_apply_all, False)

    def _send_apply_all(self):
        self._send(['--apply-base-all'], "Applying the base profile to all games", steam=True)

    def _copy(self, text: str):
        QGuiApplication.clipboard().setText(text)

    # ---- Steam games (w-242) ----
    def open_chooser(self):
        self.main.setVisible(False)
        self.chooser.setVisible(True)
        self.chooser.open()
        self.chooser.btn_back.setFocus(Qt.FocusReason.OtherFocusReason)

    def close_chooser(self):
        if not self.chooser.isVisible():
            return
        self.chooser.setVisible(False)
        self.main.setVisible(True)
        self.btn_choose.setFocus(Qt.FocusReason.OtherFocusReason)

    def back_sub(self) -> bool:
        """B / Escape: the chooser closes before the page does."""
        if self.chooser.isVisible():
            self.close_chooser()
            return True
        return False

    def _send_steam(self, jobs: list):
        """The chooser's save: the changes (the CLI records them as pending
        while Steam runs), then one write behind the Steam gate."""
        for args, title in jobs:
            self._send(args, title)
        if steam_running():           # not owned: it may wait all Steam session
            self.request.emit(['--steam-base-flush'], STEAM_FLUSH_TITLE, True, 'task')

    def _copy_install(self, pkg: str, button: QPushButton):
        QGuiApplication.clipboard().setText(install_command(pkg))
        button.setText("Copied")
        timer = button.findChild(QTimer)
        if timer is None:                     # the button's own: it goes with the button
            timer = QTimer(button)
            timer.setSingleShot(True)
            timer.setInterval(2000)
            timer.timeout.connect(lambda: button.setText("Copy install command"))
        timer.start()

    def _open_protongen(self):
        pg = shutil.which('protongen') or str(HOME / '.local/bin/protongen')
        if not QProcess.startDetached(pg, []):
            self.saved.setText(f"Couldn't start {pg}.")

    # ---- focus and layout ----
    def default_focus(self) -> QWidget:
        return self.chooser.default_focus() if self.chooser.isVisible() else self.crumb

    def fit(self, width: int):
        """Settings says how wide its column can be: two columns from
        TWO_COLUMNS_FROM up, else This PC and the rest go under the tiles."""
        narrow = width < TWO_COLUMNS_FROM
        if narrow != self._narrow:
            self._narrow = narrow
            self.cols.setDirection(QBoxLayout.Direction.TopToBottom if narrow else
                                   QBoxLayout.Direction.LeftToRight)
            self.side.setMinimumWidth(0)
            self.side.setMaximumWidth(16777215 if narrow else SIDE_W)
            if not narrow:
                self.side.setFixedWidth(SIDE_W)


# Siblings, imported last: they import this module too, and every use
# below is inside a function, so the cycle resolves at call time.
from .common import HOME  # noqa: E402
from .details import Disclosure  # noqa: E402
from .jobs import cli_json  # noqa: E402
from .launchpages import screen_mode  # noqa: E402
from .launchpanel import (_kicker, _UPSCALER_TEXT, gpu_text, LaunchPanel,  # noqa: E402
    pc_line, perf_of)  # noqa: F401  (pc_line: the strip's words, tested from here)
from .settings_controls import Switch  # noqa: E402
from .config import steam_running  # noqa: E402
from .widgets import ask, clear_layout, NoWheelCombo, TickList  # noqa: E402
