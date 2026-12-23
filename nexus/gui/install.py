"""The Install page and the watcher that offers finished downloads.

One page, two lanes (one when narrow): on the left a drop zone (a repack
folder, a .torrent, a magnet link, an .exe or a game folder, or paste), the
downloads Nexus started, the repacks ready to install as cards, and the
ways to add a game that isn't a repack; on the right the picked game's
checks and options with the Install button. With Settings > Repack
features off only the ways to add a game are there."""

import html
from datetime import datetime
from pathlib import Path

from PyQt6.QtCore import pyqtSignal, QEvent, QFileSystemWatcher, QObject, QSize, Qt, QTimer
from PyQt6.QtGui import QFont, QIcon, QKeySequence, QShortcut
from PyQt6.QtWidgets import (QAbstractSpinBox, QApplication, QBoxLayout, QButtonGroup,
    QCheckBox, QFileDialog, QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit,
    QProgressBar, QPushButton, QScrollArea, QSizePolicy, QStyle, QTextEdit, QVBoxLayout, QWidget)

from nexus import paths as NX, platform, watch
from nexus.features import has

from . import drops
from .common import CLI, HOME, INSTALL_BASE_DEFAULT
from .fmt import fmt_bytes, fmt_home, fmt_size
from .theme import G, P, scaled, SP

REPACK_STEPS = ("Picked", "Looks safe", "Options", "Install")
COVER_W, COVER_H = 48, 64   # the picked game's cover in the panel
FINDINGS_SHOWN = 3           # findings listed before "Show all"
FOLD_ITEMS = 4              # switches inside "Checks, saves and winetricks"

WIDE = 1040              # two lanes from this page width, stacked below it
PANEL_W = 400            # the right lane
CARD_GAP = SP['3']       # between ready cards
READY_COLS_MIN = 900     # lane width for three ready cards a row (else two)
OTHER_ROW_MIN = 720      # lane width for the "not a repack" rows side by side
BROWSE_WRAP = 560        # drop zone width under which Browse sits below the text
QWIDGETSIZE_MAX = 16777215


def wine_prefix_of(path: str) -> str | None:
    """The Wine prefix an .exe sits in (the folder above its drive_c), if any."""
    p = Path(path)
    return next((str(d.parent) for d in p.parents if d.name == 'drive_c'), None)


class StepRail(QWidget):
    """Four segments over their names: picked, looks safe, options, install.
    Each segment has a state (off, done, busy, current, ok, warn, danger)
    that the stylesheet colours; the words under them say it too, so the
    rail is never colour only."""

    def __init__(self, names):
        super().__init__()
        grid = QGridLayout(self)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(SP['2'])
        grid.setVerticalSpacing(SP['1_5'])
        self.names = list(names)
        self.bars, self.labels = [], []
        for i, name in enumerate(names):
            bar = QFrame()
            bar.setObjectName("RailBar")
            bar.setFixedHeight(scaled(3))
            lb = QLabel(name)
            lb.setObjectName("RailLabel")
            lb.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            grid.addWidget(bar, 0, i)
            grid.addWidget(lb, 1, i)
            grid.setColumnStretch(i, 2 if i == 1 else 1)
            self.bars.append(bar)
            self.labels.append(lb)
        self._states = ['off'] * len(names)
        self.current = -1
        self.set_current(0)

    def set_state(self, i: int, state: str, text: str | None = None):
        """Segment i in `state`, its words `text` (None: its own name)."""
        text = self.names[i] if text is None else text
        if self._states[i] == state and self.labels[i].text() == text:
            return
        self._states[i] = state
        self.labels[i].setText(text)
        for w in (self.bars[i], self.labels[i]):
            w.setProperty('state', state)
            w.style().unpolish(w)
            w.style().polish(w)

    def state(self, i: int) -> str:
        return self._states[i]

    def set_current(self, i: int):
        """Done up to i, i the current one, the rest off."""
        self.current = i
        for k in range(len(self.names)):
            self.set_state(k, 'done' if k < i else 'current' if k == i else 'off')


def _gb(n) -> str:
    """'18.4 GB', '31 GB': one decimal, none when it is a whole number."""
    return f"{n / 1e9:.1f}".removesuffix('.0') + " GB"


def facts_line(info: dict) -> tuple[str, str]:
    """The line under the game's name from `--detect`: the repack's size,
    what it needs once installed (Original Size, when known) and the free
    space where it goes, with the role to colour it. What isn't known is
    left out; too little room says so (danger below the repack's own size,
    a warning when it may not fit the installed game)."""
    size, orig, free = (info.get(k) for k in ('size_bytes', 'original_bytes', 'free_bytes'))
    parts = [_gb(size) if size else ""]
    if orig:
        parts.append(f"needs about {_gb(orig)}")
    role = 'muted'
    if free is not None:
        note = ""
        if size and free < size:
            role, note = 'danger', ", won't fit"
        elif (orig and free < orig) or (not orig and size and free < 1.5 * size):
            role, note = 'warning', ", may not fit"
        parts.append(f"{_gb(free)} free{note}")
    return " · ".join(p for p in parts if p), role


def footer_line(info: dict, admin: bool) -> str:
    """Under the Install button: where it goes, about how long it takes
    (only once Nexus has learned it) and, on Windows, that setup asks for
    admin (`admin`)."""
    parts = []
    if info.get('install_dir'):
        parts.append(f"Goes to {fmt_home(str(info['install_dir']))}")
    if info.get('eta_s'):
        m = max(1, round(info['eta_s'] / 60))
        parts.append(f"about {m} minute{'' if m == 1 else 's'}")
    if admin:
        parts.append("Windows asks for admin once")
    return " · ".join(parts)


def import_name_guess(path: str) -> str:
    """What `--import` will probably call it (the CLI decides; this fills
    the placeholder): GOG's setup_<name>_<version>… tidied, or the folder."""
    import re
    p = Path(path)
    stem = p.stem if p.suffix.lower() in ('.exe', '.msi') else p.name
    m = re.match(r'^setup_(.+?)(?:_v?\d[\w.]*)?(?:_\(\d+bit\))?(?:_\(\d+\))*$', stem, re.I)
    stem = re.sub(r'[_.]+', ' ', m.group(1) if m else stem).strip()
    return stem[:1].upper() + stem[1:]


def base_new_games() -> bool:
    """Whether new installs follow the base launch profile (w-181): the
    CLI's launch_base.json says so (on by default); before it exists, only
    when protongen has a default to import. Read-only here."""
    import json
    try:
        data = json.loads((NX.DATA_DIR / 'launch_base.json').read_text(encoding='utf-8'))
    except OSError:
        return protongen_has_default()
    except ValueError:
        return False
    if not isinstance(data, dict) or not data.get('new_games', True):
        return False
    prof = data.get('profile') if isinstance(data.get('profile'), dict) else {}
    return any(prof.get(k) for k in ('env', 'wrappers', 'args'))     # an empty base: no


def base_offer() -> tuple[bool, bool, list[dict]]:
    """Install's "Use my base profile" (w-186): (offered: the base sets
    something, or protongen has a default it will import; ticked: new games
    follow it; the base's tiles for the chips, from launch_base.json with
    no PC gating, [] before it exists). As launchbase.offer_base_on_install,
    read-only here."""
    import json
    try:
        data = json.loads((NX.DATA_DIR / 'launch_base.json').read_text(encoding='utf-8'))
    except OSError:
        has_pg = protongen_has_default()
        return has_pg, has_pg, []
    except ValueError:
        return False, False, []
    if not isinstance(data, dict):
        return False, False, []
    prof = data.get('profile') if isinstance(data.get('profile'), dict) else {}
    if not any(prof.get(k) for k in ('env', 'wrappers', 'args')):
        return False, False, []
    from nexus import launchtiles
    try:
        tiles = launchtiles.tiles({}, None, prof, None, 'base')
    except (TypeError, ValueError, KeyError):
        tiles = []
    return True, bool(data.get('new_games', True)), tiles


def protongen_has_default() -> bool:
    """Whether protongen has a default profile saved (`global_profile`)."""
    try:
        import tomllib
        with open(NX.PROTONGEN_CONFIG / 'state.toml', 'rb') as f:
            return isinstance(tomllib.load(f).get('global_profile'), dict)
    except (OSError, ValueError):
        return False


class RepackWatcher(QObject):
    """Notices repack downloads in the scan folders. A QFileSystemWatcher
    catches new folders; while one is still downloading a slow poll follows
    it. A folder is announced (`ready`) once it's complete and its size held
    still between two scans, and only once (nexus/watch.py, shared with
    the background agent).
    Every scan's candidates also go out as `scanned` (update detection)."""
    ready = pyqtSignal(dict)
    scanned = pyqtSignal(list)

    POLL_MS = 15000

    def __init__(self, prefs, parent=None):
        super().__init__(parent)
        self.prefs = prefs
        self.fs = QFileSystemWatcher(self)
        self.fs.directoryChanged.connect(self._soon)
        self.debounce = QTimer(self)
        self.debounce.setSingleShot(True)
        self.debounce.setInterval(3000)
        self.debounce.timeout.connect(self.scan)
        self.poll = QTimer(self)
        self.poll.setInterval(self.POLL_MS)
        self.poll.timeout.connect(self.scan)
        self._skip: set[str] = set()                  # folders Nexus installs itself
        self._sizes: dict[str, int] = {}
        self._busy = False
        self.enabled = True                           # Settings > Repack features
        watch.migrate(prefs.seen_repacks)             # once: it used to live in library.json

    def set_enabled(self, on: bool):
        """Off: no scans and no folders watched; on again: a scan soon."""
        if on == self.enabled:
            return
        self.enabled = on
        if on:
            self.start(3000)
            return
        self.debounce.stop()
        self.poll.stop()
        if self.fs.directories():
            self.fs.removePaths(self.fs.directories())

    def start(self, delay_ms: int = 8000):
        """First scan a little after startup (a child timer: it dies with us)."""
        self.debounce.start(delay_ms)

    def _soon(self, _path=None):
        self.debounce.start(3000)

    def scan(self):
        if self._busy or not self.enabled:
            return
        self._busy = True
        cli_json(['--scan', '--json'], self._done, 120000)

    def _done(self, data, _err):
        self._busy = False
        if data is None:
            return
        try:
            self.fs.directories()
        except RuntimeError:                   # the window closed while we scanned
            return
        dirs = [d for d in (data.get('scan_dirs') or [data.get('scan_dir')])
                if d and Path(d).is_dir()]
        old = set(self.fs.directories())
        if old - set(dirs):
            self.fs.removePaths(list(old - set(dirs)))
        if set(dirs) - old:
            self.fs.addPaths(sorted(set(dirs) - old))
        cands = data.get('candidates') or []
        self.scanned.emit(cands)
        self.handle(cands)

    def mark_seen(self, path: str):
        """A folder Nexus is already installing (a finished torrent): never
        offer it as a new download too."""
        self._skip.add(str(Path(path)))

    def handle(self, cands: list[dict]):
        # Under watch.py's lock: the background agent scans the same folders,
        # and whichever of us sees a finished download first announces it.
        with watch.edit_seen() as box:
            ready, box['seen'], waiting = watch.triage(cands, box['seen'], self._sizes,
                                                       self._skip)
        for c in ready:
            self.ready.emit(c)
        if waiting and not self.poll.isActive():
            self.poll.start()
        elif not waiting:
            self.poll.stop()


class DropZone(QFrame):
    """The page's front door: a dashed target for a repack folder, a .torrent,
    a magnet link, an .exe or a game folder, with Browse and a paste hint.
    The window owns the drag events (it accepts the drops); it lights this
    up with set_hover() while a drag with something usable is over the page."""
    browse = pyqtSignal()

    def __init__(self):
        super().__init__()
        self.setObjectName("DropZone")
        self.setProperty('hover', False)
        self.lay = QBoxLayout(QBoxLayout.Direction.LeftToRight, self)
        self.lay.setContentsMargins(SP['5'], SP['5'], SP['5'], SP['5'])
        self.lay.setSpacing(SP['4'])
        head = QHBoxLayout()
        head.setSpacing(SP['4'])
        head.addWidget(icon_tile(G['download'], 56, 26), 0, Qt.AlignmentFlag.AlignVCenter)
        text = QVBoxLayout()
        text.setSpacing(SP['1'])
        self.title = label("", "ChoiceTitle", wrap=True)
        self.sub = label("", "Muted", wrap=True)
        text.addWidget(self.title)
        text.addWidget(self.sub)
        head.addLayout(text, 1)
        self.lay.addLayout(head, 1)
        self.browse_btn = QPushButton("Browse…")
        self.browse_btn.clicked.connect(self.browse)
        self.lay.addWidget(self.browse_btn, 0, Qt.AlignmentFlag.AlignVCenter)

    def set_text(self, title: str, sub: str):
        self.title.setText(title)
        self.sub.setText(sub)

    def set_hover(self, on: bool):
        if self.property('hover') == on:
            return
        self.setProperty('hover', on)
        self.style().unpolish(self)
        self.style().polish(self)

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        narrow = self.width() < BROWSE_WRAP
        d = QBoxLayout.Direction.TopToBottom if narrow else QBoxLayout.Direction.LeftToRight
        if self.lay.direction() != d:
            self.lay.setDirection(d)
            self.lay.setAlignment(self.browse_btn, Qt.AlignmentFlag.AlignLeft if narrow
                                  else Qt.AlignmentFlag.AlignVCenter)


def icon_tile(glyph: str, size: int, px: int) -> QFrame:
    """A glyph in an accent colour on a small rounded tile (#IconTile)."""
    tile = QFrame()
    tile.setObjectName("IconTile")
    tile.setFixedSize(size, size)
    lay = QVBoxLayout(tile)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.addWidget(icon_label(glyph, px, P['accent']), 0, Qt.AlignmentFlag.AlignCenter)
    return tile


def fmt_day(ts) -> str:
    """'12 Nov' from an epoch time ('' when there is none)."""
    try:
        d = datetime.fromtimestamp(float(ts))
    except (TypeError, ValueError, OSError, OverflowError):
        return ""
    return f"{d.day} {d:%b}"


class DownloadRow(QFrame):
    """One Downloading row: cover, name, the pipeline card's line, a thin
    bar, and "Installs when done" on the right. Kept between polls; `set`
    only changes text, so nothing is rebuilt or fetched again."""
    COVER = (40, 56)

    def __init__(self, h: str, chip: QPushButton):
        super().__init__()
        self.hash, self.title, self.appid = h, '', None
        self.auto = False                    # what the poll last said
        self.syncing = False                 # setting the chip from code
        self.setObjectName("Card")
        row = QHBoxLayout(self)
        row.setContentsMargins(SP['3'], SP['2'], SP['3'], SP['2'])
        row.setSpacing(SP['3'])
        self.cover = QLabel()
        self.cover.setFixedSize(scaled(self.COVER[0]), scaled(self.COVER[1]))
        row.addWidget(self.cover)
        col = QVBoxLayout()
        col.setSpacing(SP['1'])
        self.name = ElideLabel('', "ChoiceTitle")
        self.state = ElideLabel('', "Muted")
        self.bar = QProgressBar()
        self.bar.setObjectName("CardProgress")
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(4)
        self.bar.setRange(0, 1000)
        for w in (self.name, self.state, self.bar):
            col.addWidget(w)
        row.addLayout(col, 1)
        self.chip = chip
        row.addWidget(chip, 0, Qt.AlignmentFlag.AlignVCenter)

    def set(self, r: dict, card: dict | None, want: bool | None):
        self.title = (card or {}).get('title') or r.get('title') or r.get('name') or r['hash'][:12]
        self.appid = r.get('appid') or (card or {}).get('appid')
        self.name.setText(self.title)
        if card:                                   # what the Downloads page says
            from .pipeline_view import state_text
            self.state.setText(state_text(card))
            frac = card.get('overall')
            self.bar.setValue(int(1000 * frac) if frac is not None else
                              int(10 * (r.get('percent') or 0)))
        else:
            self.state.setText("Error: " + r['error'] if r.get('error') else
                               "Downloaded" if r.get('done') else "Paused" if r.get('paused')
                               else f"{r.get('percent', 0):.0f}%"
                               + (f" · {fmt_bytes(r['rate'])}/s" if r.get('rate') else ''))
            self.bar.setValue(int(10 * (r.get('percent') or 0)))
        self.auto = bool(r.get('auto_install'))
        self.show_auto(self.auto if want is None else want)
        self.chip.setVisible(not r.get('install_started'))

    def show_auto(self, on: bool):
        self.syncing = True
        self.chip.setChecked(on)
        self.chip.setText("Installs when done" if on else "Won't install")
        self.syncing = False

    def paint(self, set_cover):
        set_cover(self.cover, self.title or "?", self.appid, scaled(self.COVER[0]),
                  scaled(self.COVER[1]))


class InstallPage(QWidget):
    """What are we playing next? Two lanes (one below WIDE): on the left the
    drop zone, what's downloading, the repacks ready to install and the
    ways to add a game that isn't a repack; on the right the card with
    the picked game's name, checks and options, and the Install button."""
    submit = pyqtSignal(list, str, str)     # (argv, game name, slug or '')
    reindex = pyqtSignal()
    pasted = pyqtSignal(list)               # Ctrl+V: drops.classify() of the clipboard
    auto_install = pyqtSignal(str, bool)    # (torrent hash, on): "Installs when done" flipped
    make_room = pyqtSignal(str, object, object)   # (where, short by, incoming): won't fit
    # (w-192; object: byte counts overflow a C int)

    def __init__(self):
        super().__init__()
        self._mode = 'repack'
        self._repacks = True
        self._kind = None                  # 'exe' | 'import' for "Add a game", else None
        self._detected = {}
        self._fresh = []
        self._narrow = None
        self._card_w = 0
        self._dl_rows: dict[str, DownloadRow] = {}   # Downloading rows, by torrent hash
        self._auto_want: dict[str, bool] = {}        # a flipped toggle until a poll shows it
        self.covers = CoverSource(self)
        self.covers.ready.connect(self._paint_covers)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        outer.addWidget(self.scroll)
        body = QWidget()
        bl = QVBoxLayout(body)
        bl.setContentsMargins(SP['5'], SP['5'], SP['5'], SP['5'])
        bl.setSpacing(SP['4'])
        self.eyebrow = label("INSTALL", "Eyebrow")
        spaced = self.eyebrow.font()
        spaced.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 1.5)
        self.eyebrow.setFont(spaced)
        self.title = label("", "PageHeading")
        bl.addWidget(self.eyebrow)
        bl.addWidget(self.title)
        bl.addSpacing(SP['2'])
        self.lanes = QGridLayout()
        self.lanes.setContentsMargins(0, 0, 0, 0)
        self.lanes.setHorizontalSpacing(SP['4'])
        self.lanes.setVerticalSpacing(SP['4'])
        bl.addLayout(self.lanes)
        bl.addStretch(1)
        self.scroll.setWidget(body)
        self.scroll.viewport().installEventFilter(self)   # refit once the viewport is sized
        # Ctrl+V on this page adds what the clipboard holds (a magnet, a
        # .torrent, a folder); a text field with focus pastes as usual.
        paste = QShortcut(QKeySequence(QKeySequence.StandardKey.Paste), self)
        paste.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        paste.activated.connect(self.paste)

        # ---- the left lane ----
        self.left = QWidget()
        ll = QVBoxLayout(self.left)
        ll.setContentsMargins(0, 0, 0, 0)
        ll.setSpacing(SP['4'])
        self.drop_zone = DropZone()
        self.drop_zone.browse.connect(self._browse_click)
        ll.addWidget(self.drop_zone)
        # Everything repack-only, hidden with Settings > Repack features off.
        self.repack_box = QWidget()
        rl = QVBoxLayout(self.repack_box)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.setSpacing(SP['4'])
        self.dl_box = QWidget()                # downloads handed to the torrent client
        dl = QVBoxLayout(self.dl_box)
        dl.setContentsMargins(0, 0, 0, 0)
        dl.setSpacing(SP['2'])
        dl.addWidget(label("DOWNLOADING", "StatLabel"))
        self.dl_list = QVBoxLayout()
        self.dl_list.setSpacing(SP['2'])
        dl.addLayout(self.dl_list)
        rl.addWidget(self.dl_box)
        self.ready_head = QWidget()
        hr = QHBoxLayout(self.ready_head)
        hr.setContentsMargins(0, 0, 0, 0)
        hr.setSpacing(SP['3'])
        self.scan_label = label("READY TO INSTALL", "StatLabel")
        self.ready_count = label("", "Muted")
        # Gives way first in a narrow lane (big fonts, Size 150 %): it may be
        # cut, but never pushes the page wider than the window.
        self.ready_count.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        hr.addWidget(self.scan_label)
        hr.addWidget(self.ready_count, 1)
        self.btn_all = QPushButton("Install all")
        self.btn_all.setObjectName("Ghost")
        self.btn_all.setToolTip("Queue every finished download that isn't installed yet, "
                                "with the options on the right; they install one after another")
        self.btn_all.clicked.connect(self._install_all)
        hr.addWidget(self.btn_all)
        rl.addWidget(self.ready_head)
        self.scan_list = QVBoxLayout()         # messages: scanning, nothing, failed
        self.scan_list.setSpacing(SP['1'])
        rl.addLayout(self.scan_list)
        self.scan_cards = QWidget()            # what is ready, as game cards
        self.scan_flow = FlowLayout(self.scan_cards, 0, CARD_GAP)
        rl.addWidget(self.scan_cards)
        self.ready_group = QButtonGroup(self)
        self.ready_group.setExclusive(True)
        ll.addWidget(self.repack_box)
        self.ready_head.setVisible(False)
        self.btn_all.setVisible(False)
        self.dl_box.setVisible(False)

        # ---- "Not a repack?": the other ways in ----
        self.other = QWidget()
        ol = QVBoxLayout(self.other)
        ol.setContentsMargins(0, 0, 0, 0)
        ol.setSpacing(SP['2'])
        self.other_head = QWidget()
        oh = QHBoxLayout(self.other_head)
        oh.setContentsMargins(0, 0, 0, 0)
        self.other_label = label("NOT A REPACK?", "StatLabel")
        oh.addWidget(self.other_label)
        oh.addStretch(1)
        self.found_btn = QPushButton("Find games already in the install folder")
        self.found_btn.setObjectName("Ghost")
        self.found_btn.setToolTip("Adds games that are in the install folder but missing from "
                                  "the library (e.g. after moving machines)")
        self.found_btn.clicked.connect(self.reindex)
        oh.addWidget(self.found_btn)
        ol.addWidget(self.other_head)
        self.other_row = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        self.other_row.setSpacing(SP['2'])
        self.add_cards = {}
        for key, glyph, title, note, fn in (
                ('exe', G['lock'], "Already installed", "Pick its .exe, it stays put",
                 self._browse_exe),
                ('installer', G['package'], "From an installer",
                 ".exe or .msi, e.g. from GOG", self._browse_installer),
                ('folder', G['folder'], "From a game folder",
                 "Copied into its own prefix" if has('proton') else "Added where it is",
                 self._browse_game_folder)):
            c = ChoiceCard(title)
            c.setCheckable(False)
            c.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            row = QWidget()
            rh = QHBoxLayout(row)
            rh.setContentsMargins(0, 0, 0, 0)
            rh.setSpacing(SP['3'])
            rh.addWidget(icon_tile(glyph, 36, 16), 0, Qt.AlignmentFlag.AlignVCenter)
            txt = QVBoxLayout()
            txt.setSpacing(0)
            txt.addWidget(ElideLabel(title, "ChoiceTitle"))
            c.note = ElideLabel(note, "ChoiceNote")
            txt.addWidget(c.note)
            rh.addLayout(txt, 1)
            c.add(row)
            c.clicked.connect(fn)
            self.other_row.addWidget(c, 1)
            self.add_cards[key] = c
        ol.addLayout(self.other_row)

        # ---- the right lane: the picked game and how to install it ----
        self._verdict = None               # the safety look: None until it answers
        self._hv = False                   # a hypervisor repack here (Proton only)
        self._checking = False             # a safety look is running
        self._safety_info = None           # what to show under the rail
        self._show_all = False             # every finding, not the first three
        self._prefill = None
        self._ending_name = False
        self._from_panel = False           # True while the Install button's submit goes out
        self.panel = QFrame()
        self.panel.setObjectName("Card")
        lay = QVBoxLayout(self.panel)
        lay.setContentsMargins(SP['4'], SP['4'], SP['4'], SP['4'])
        lay.setSpacing(SP['3'])
        # the game: cover, name (click to rename), facts
        head = QHBoxLayout()
        head.setSpacing(SP['3'])
        self.cover = QLabel()
        self.cover.setFixedSize(scaled(COVER_W), scaled(COVER_H))
        head.addWidget(self.cover, 0, Qt.AlignmentFlag.AlignTop)
        col = QVBoxLayout()
        col.setSpacing(SP['0_5'])
        self.title_btn = QPushButton()
        self.title_btn.setObjectName("PanelTitle")
        self.title_btn.setFlat(True)
        self.title_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.title_btn.clicked.connect(self._edit_name)
        col.addWidget(self.title_btn)
        self.hint = label("", "RowTitle", wrap=True)    # in the title's place: nothing picked
        col.addWidget(self.hint)
        self.name = QLineEdit()
        self.name.textChanged.connect(lambda _: (self._check(), self._sync_panel()))
        self.name.editingFinished.connect(self._end_name)
        col.addWidget(self.name)
        self.facts = label("", "Muted", wrap=True)
        facts = QHBoxLayout()
        facts.setSpacing(SP['2'])
        facts.addWidget(self.facts, 1)
        # "won't fit": the games to remove so it does (w-192)
        self.btn_room = QPushButton("Make room…")
        self.btn_room.setObjectName("OvLink")
        self.btn_room.clicked.connect(self._make_room)
        facts.addWidget(self.btn_room, 0, Qt.AlignmentFlag.AlignTop)
        col.addLayout(facts)
        col.addStretch(1)
        head.addLayout(col, 1)
        lay.addLayout(head)
        self.name.setVisible(False)
        self.folder = QLineEdit()          # what is picked (state; never shown)
        self.folder.setReadOnly(True)
        lay.addWidget(self.folder)
        self.folder.setVisible(False)
        # "Add a game": what was picked, and the prefix choice for an .exe.
        self.add_box = QWidget()
        al = QVBoxLayout(self.add_box)
        al.setContentsMargins(0, 0, 0, 0)
        al.setSpacing(SP['2'])
        self.picked = label("", "Muted", wrap=True)
        al.addWidget(self.picked)
        self.in_prefix = QCheckBox("Run it in the Wine prefix it's in")
        self.in_prefix.setToolTip("Use the other launcher's prefix (needed when the game "
                                  "wants that launcher running). Proton may update the prefix.")
        al.addWidget(self.in_prefix)
        lay.addWidget(self.add_box)
        self.warning = label("", None, wrap=True)
        self.warning.setStyleSheet(f"color: {P['warning']};")
        lay.addWidget(self.warning)
        # the rail: picked, looks safe, options, install
        self.steps = StepRail(REPACK_STEPS)
        lay.addWidget(self.steps)
        # The safety look at the folder (`--check-repack`): findings, at most three.
        self.safety = label("", None, wrap=True)
        lay.addWidget(self.safety)
        self.show_all = QPushButton()
        self.show_all.setObjectName("Ghost")
        self.show_all.clicked.connect(self._expand_findings)
        lay.addWidget(self.show_all, 0, Qt.AlignmentFlag.AlignLeft)
        srow = QHBoxLayout()
        self.safety_ok = QCheckBox("I've looked at it — install anyway")
        self.safety_ok.toggled.connect(lambda _on: self._sync_panel())
        srow.addWidget(self.safety_ok)
        srow.addStretch()
        self.btn_clam = QPushButton("Scan with ClamAV")
        self.btn_clam.clicked.connect(lambda: self._safety_check(clamav=True))
        srow.addWidget(self.btn_clam)
        lay.addLayout(srow)
        # where it shows up: chips
        self.shows_label = label("SHOWS UP IN", "StatLabel")
        lay.addWidget(self.shows_label)
        chips = QWidget()
        flow = FlowLayout(chips, 0, SP['2'])
        self.artwork = self._chip("Fetch artwork", "Fetch artwork",
                                  "Download cover art for the library")
        self.desktop = self._chip("App menu", "Add to the app menu")
        self.steam = self._chip("Steam", "Add to Steam")
        self.heroic = self._chip("Heroic", "Add to Heroic")
        self.artwork.setChecked(True)
        for c in (self.artwork, self.desktop, self.steam, self.heroic):
            if c is self.heroic and not has('heroic'):
                c.setParent(chips)          # Windows: no Heroic, no chip in the row
                continue
            flow.addWidget(c)
        lay.addWidget(chips)
        # how it installs: switch rows
        self.how_label = label("HOW IT INSTALLS", "StatLabel")
        lay.addWidget(self.how_label)
        self.silent = Switch("Quiet install")
        self.silent_row = self._row("Quiet install", "No setup window, default languages",
                                    self.silent)
        self.silent.setToolTip("FitGirl's installer runs silently with its default choices "
                               "(languages, optional parts) into the game's own folder. "
                               "Untick to click through the setup window yourself.")
        # Unticked: the game starts plain and doesn't follow the base (w-186).
        self.use_base = Switch("Use my base profile")
        self.use_base_row = self._row("Use my base profile", "Unticked: this game starts plain "
                                      "and doesn't follow the base.", self.use_base)
        # the base's switches wrap under the name (a plain row ran wider than
        # the text column and spilled over the line and the switch)
        chips_host = QWidget()
        self.use_base_chips = FlowLayout(chips_host, 0, SP['1'])
        texts = next(lay_ for lay_ in self.use_base_row.findChildren(QVBoxLayout)
                     if lay_.indexOf(self.use_base_row.title) >= 0)
        texts.insertWidget(1, chips_host)                   # under the name
        how = QVBoxLayout()
        how.setSpacing(0)
        how.addWidget(self.silent_row)
        how.addWidget(self.use_base_row)
        lay.addLayout(how)
        # the fold: checks, saves and winetricks
        body = QWidget()
        bl2 = QVBoxLayout(body)
        bl2.setContentsMargins(SP['3'], 0, SP['3'], 0)
        bl2.setSpacing(0)
        self.verify = Switch("Verify checksums first")
        self.import_save = Switch("Import a previous save backup")
        self.skipmem = Switch("Skip the memory check")
        self.skipdisk = Switch("Skip the disk-space check")
        self._fold_rows = []
        for sw, title, desc in (
                (self.verify, "Verify checksums first", "Slow, catches a damaged download"),
                (self.import_save, "Import a previous save backup",
                 "Restores saves from an earlier install"),
                (self.skipmem, "Skip the memory check", "For when the check is wrong"),
                (self.skipdisk, "Skip the disk-space check", "Install even if space looks short")):
            row = self._row(title, desc, sw)
            bl2.addWidget(row)
            self._fold_rows.append(row)
        self.deps_row = QWidget()
        dl2 = QVBoxLayout(self.deps_row)
        dl2.setContentsMargins(0, SP['2'], 0, SP['2'])
        dl2.setSpacing(SP['1'])
        dl2.addWidget(label("Extra winetricks verbs", "RowTitle"))
        self.deps = QLineEdit()
        self.deps.setPlaceholderText("Usually none (e.g. vcrun2019)")
        dl2.addWidget(self.deps)
        bl2.addWidget(self.deps_row)
        self.more = Disclosure('install_more', "Checks, saves and winetricks", G['shield'], body)
        lay.addWidget(self.more)
        for sw in (self.silent, self.use_base, self.verify, self.import_save, self.skipmem,
                   self.skipdisk, self.steam, self.heroic, self.desktop, self.artwork):
            sw.toggled.connect(lambda _on: self._sync_panel())
        self.deps.textChanged.connect(lambda _t: self._sync_panel())
        # Why the install folder is a poor place for games (Windows: OneDrive,
        # Program Files, a network drive, a long path); hidden when it's fine.
        self.base_note = plain_label("", None, wrap=True)
        self.base_note.setStyleSheet(f"color: {P['warning']};")
        lay.addWidget(self.base_note)
        self.btn_go = QPushButton("Install")
        self.btn_go.setObjectName("Primary")
        self.btn_go.setIcon(QIcon(glyph_pixmap(G['download'], P['on_accent'], scaled(16))))
        self.btn_go.setIconSize(QSize(scaled(16), scaled(16)))
        self.btn_go.setMinimumHeight(SP['8'] + SP['3'])
        self.btn_go.clicked.connect(self._go)
        lay.addWidget(self.btn_go)
        self._go_text = "Install"
        self.footer = label("", "Muted", wrap=True)
        self.footer.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(self.footer)
        for w in (self.warning, self.safety, self.show_all, self.safety_ok, self.btn_clam,
                  self.picked, self.in_prefix, self.base_note, self.facts, self.footer,
                  self.btn_room):
            w.setVisible(False)
        # Windows: setup.exe runs as itself, no prefix, no Proton, no Heroic
        # (hide the widget and its row: these were never shown, and a
        # parentless show() is a window).
        if not has('launch_profiles'):
            self.use_base.setVisible(False)
            self.use_base_row.setVisible(False)
        if not has('proton'):
            self.deps.setVisible(False)
            self.deps_row.setVisible(False)
        if not has('heroic'):
            self.heroic.setVisible(False)
        if not has('desktop_entry'):
            self.desktop.setText("Start Menu")
            self.desktop.setAccessibleName("Start Menu shortcut")
        self._look()
        self.set_mode('repack')
        self._fit()

    # ---- the shell: two lanes, or one ----
    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        self._fit()

    def eventFilter(self, obj, ev):
        if ev.type() == QEvent.Type.Resize and obj is self.scroll.viewport():
            self._size_lane()
        return super().eventFilter(obj, ev)

    def _fit(self):
        narrow = self.width() < WIDE
        if narrow != self._narrow:
            self._place(narrow)
        self._size_lane()
        self._sync_panel()                       # the title and button text follow the width

    def _place(self, narrow: bool):
        """Wide: left lane (drop zone, downloads, ready) over "not a repack",
        the panel beside both. Narrow: drop zone .. ready, the panel, then
        "not a repack"."""
        self._narrow = narrow
        g = self.lanes
        for w in (self.left, self.panel, self.other):
            g.removeWidget(w)
        top = Qt.AlignmentFlag.AlignTop
        if narrow:
            g.addWidget(self.left, 0, 0)
            g.addWidget(self.panel, 1, 0, top)
            g.addWidget(self.other, 2, 0)
            self.panel.setMinimumWidth(0)
            self.panel.setMaximumWidth(QWIDGETSIZE_MAX)
            g.setRowStretch(2, 0)
        else:
            g.addWidget(self.left, 0, 0)
            g.addWidget(self.other, 1, 0)
            g.addWidget(self.panel, 0, 1, 3, 1, top)
            g.setRowStretch(2, 1)              # spare height goes below both lanes
            self.panel.setFixedWidth(PANEL_W)
        g.setColumnStretch(0, 1)
        g.setColumnStretch(1, 0)

    def lane_width(self) -> int:
        """How wide the left lane is (the whole width when stacked)."""
        bar = self.style().pixelMetric(QStyle.PixelMetric.PM_ScrollBarExtent)
        # The narrower of the style's guess and the real viewport: on Windows
        # the styled scroll bar is wider than the metric (an 8 px overflow at
        # 1100 wide), and the viewport is only right once the page is laid out.
        w = self.width() - 2 * SP['5'] - bar
        view = self.scroll.viewport().width()
        if view > 0:
            w = min(w, view - 2 * SP['5'])
        return w if self._narrow else w - PANEL_W - SP['4']

    def _size_lane(self):
        lane = self.lane_width()
        self.other_row.setDirection(QBoxLayout.Direction.TopToBottom if lane < OTHER_ROW_MIN
                                    else QBoxLayout.Direction.LeftToRight)
        cols = 3 if lane >= READY_COLS_MIN else 2
        w = max(140, (lane - (cols - 1) * CARD_GAP) // cols)
        if w != self._card_w:
            self._card_w = w
            for i in range(self.scan_flow.count()):
                self._fit_card(self.scan_flow.itemAt(i).widget())

    def _fit_card(self, card):
        inner = self._card_w - 2 * SP['2_5']
        h = inner * 9 // 16
        card.setFixedWidth(self._card_w)
        art = getattr(card, 'art', None)
        if art is not None:
            art.setFixedSize(inner, h)
            self._set_cover(art, card.title_text, getattr(card, 'appid', None), inner, h)
        else:                                  # a skeleton card: its spacer takes the art's size
            card.spacer.setFixedSize(inner, h)

    def _look(self):
        """The heading and the drop zone's words, for repacks on or off."""
        on = self._repacks
        self.title.setText("What are we playing next?" if on else "Add a game")
        self.drop_zone.set_text(
            "Drop a repack folder, a .torrent or a magnet link" if on else
            "Drop a game folder, an installer or an .exe",
            "Or paste with Ctrl+V. Downloads go to your torrent client and install when "
            "they finish." if on else "Or paste with Ctrl+V.")
        self.repack_box.setVisible(on)
        self.other_head.setVisible(on)

    def _browse_click(self):
        (self._browse if self._repacks else self._browse_game_folder)()

    def paste(self):
        if isinstance(QApplication.focusWidget(),
                      (QLineEdit, QTextEdit, QPlainTextEdit, QAbstractSpinBox)):
            return
        self.pasted.emit(drops.from_mime(QApplication.clipboard().mimeData()))

    def set_repacks(self, on: bool):
        """Settings > Repack features: off leaves only "Add a game"."""
        self._repacks = on
        self._look()
        if not on:
            self.set_mode('game')
        elif self._mode != 'repack' and self._kind is None:
            self.set_mode('repack')

    def set_mode(self, mode: str):
        """What the right panel is for: a repack (checks, options) or a game
        that isn't one (what was picked, the button)."""
        if mode == 'repack' and not self._repacks:
            mode = 'game'
        self._mode = mode
        repack = mode == 'repack'
        self.steps.setVisible(repack)
        self.add_box.setVisible(not repack)
        self.silent_row.setVisible(repack)
        self.more.setVisible(repack)
        self.how_label.setVisible(repack or not self.use_base_row.isHidden())
        self._clear_pick()

    def _sync_base(self):
        """"Use my base profile": shown only when there is a base to offer
        (launch profiles here, and a base that sets something), ticked when
        new games follow it, with the base's switches as chips."""
        offered, ticked, tiles = base_offer() if has('launch_profiles') else (False, False, [])
        self.use_base_row.setVisible(offered)
        self.use_base.setChecked(offered and ticked)
        clear_layout(self.use_base_chips)
        shown, more, every = base_chips(tiles, 3)
        for text in shown + ([f"+{more}"] if more else []):
            self.use_base_chips.addWidget(chip_label(text, ", ".join(every)))
        tip = ("The game starts from your base launch profile (Settings › Playing) and follows "
               "it: " + (", ".join(every) if every else "your protongen defaults") + ". "
               "Unticked: it starts plain.")
        self.use_base.setToolTip(tip)
        self.use_base_row.setToolTip(tip)

    def _clear_pick(self):
        self._import, self._kind = None, None
        self.folder.clear()
        self._end_name(keep=False)
        self.name.clear()
        self.name.setPlaceholderText("")
        self._detected = {}
        self._reset_look()
        for w in (self.warning, self.safety_ok, self.btn_clam, self.picked, self.in_prefix):
            w.setVisible(False)
        self.in_prefix.setChecked(False)
        self._uncheck_ready()
        self._sync_panel()

    def _uncheck_ready(self):
        """No ready card marked (an exclusive group can't uncheck its last one)."""
        self.ready_group.setExclusive(False)
        for b in self.ready_group.buttons():
            b.setChecked(False)
        self.ready_group.setExclusive(True)

    def _chip(self, text: str, accessible: str, tip: str = "") -> QPushButton:
        """A toggle in the "Shows up in" row; ticked ones carry a check, so
        the state is not colour only."""
        b = QPushButton(text)
        b.setObjectName("Chip")
        b.setCheckable(True)
        b.setAccessibleName(accessible)
        b.setCursor(Qt.CursorShape.PointingHandCursor)
        b.setToolTip(tip)
        b.toggled.connect(lambda on, c=b: c.setIcon(
            QIcon(glyph_pixmap(G['check'], P['accent'], scaled(12))) if on else QIcon()))
        return b

    def _row(self, title: str, desc: str, switch) -> "SettingRow":
        row = SettingRow(title, desc, switch)
        row.rule.setVisible(False)
        return row

    def _reset_look(self):
        """No safety answer yet (a new pick, or the mode changed)."""
        self._verdict, self._hv, self._checking = None, False, False
        self._safety_info, self._show_all = None, False
        self.safety.setVisible(False)
        self.show_all.setVisible(False)
        self.safety_ok.setVisible(False)
        self.safety_ok.setChecked(False)

    def _edit_name(self):
        """The title becomes the name field (empty it means "as detected")."""
        if not self.folder.text().strip():
            return
        shown = self.name.text() or self.name.placeholderText()
        self._prefill = shown if not self.name.text() else None
        self.name.blockSignals(True)
        self.name.setText(shown)
        self.name.blockSignals(False)
        self.name.setVisible(True)
        self.title_btn.setVisible(False)
        self.name.setFocus()
        self.name.selectAll()

    def _end_name(self, keep: bool = True):
        """Back to the title. Focus leaves the field before it hides (a hidden
        focused field hands focus to anything)."""
        if self._ending_name or self.name.isHidden():
            return
        self._ending_name = True
        try:
            self.title_btn.setVisible(bool(self.folder.text().strip()))
            self.title_btn.setFocus()
            self.name.setVisible(False)
            if self._prefill is not None and self.name.text() == self._prefill:
                self.name.blockSignals(True)
                self.name.clear()                  # untouched: still "as detected"
                self.name.blockSignals(False)
            self._prefill = None
        finally:
            self._ending_name = False
        if keep:
            self._check()
            self._sync_panel()

    def _expand_findings(self):
        self._show_all = True
        self._render_safety()

    def _render_safety(self):
        """The findings under the rail: the heading, at most three of them
        (Show all N for the rest), ClamAV's word."""
        info = self._safety_info
        if not info or self._mode != 'repack':
            self.safety.setVisible(False)
            self.show_all.setVisible(False)
            return
        items = info['items']
        shown = items if self._show_all else items[:FINDINGS_SHOWN]
        self.safety.setText(info['head'] + "".join(shown) + info['tail'])
        self.safety.setStyleSheet(f"color: {P[info['role']]};")
        self.safety.setVisible(True)
        more = len(items) > len(shown)
        self.show_all.setText(f"Show all {len(items)}")
        self.show_all.setVisible(more)

    def _set_elided(self, btn: QPushButton, text: str, avail: int):
        """`text` on a button, cut to `avail` px with … (the Install button
        keeps the whole text as its tooltip)."""
        cut = btn.fontMetrics().elidedText(text, Qt.TextElideMode.ElideRight, avail) \
            if avail > 0 else text
        btn.setText(cut)
        if btn is self.btn_go:
            btn.setToolTip(text if cut != text else "")

    def _sync_panel(self):
        """Everything the panel shows that follows from the pick, the mode,
        the safety look and what `--detect` said: title, cover, facts, rail,
        the Install button and its footer."""
        folder = self.folder.text().strip()
        picked = bool(folder)
        repack = self._mode == 'repack'
        name = self.name.text().strip() or self.name.placeholderText().strip()
        shown = name or (Path(folder).name if picked else "")
        # the game
        hint = ("Pick a repack, drop one, or paste a link" if repack
                else "Pick what to add on the left")
        self.hint.setText(hint)
        self.hint.setVisible(not picked)
        editing = not self.name.isHidden()
        self.title_btn.setText(shown or hint)
        self.title_btn.setToolTip("Rename" + (f"\n{folder}" if picked else ""))
        self.title_btn.setVisible(picked and not editing)
        avail = max(0, self.panel.width() - 2 * SP['4'] - scaled(COVER_W) - SP['3'])
        if picked:
            self._set_elided(self.title_btn, shown, avail)
        key = (shown if picked else "", self._pick_appid(folder) if picked else None)
        if key != getattr(self, '_cover_key', None):
            self._cover_key = key
            self._set_cover(self.cover, key[0] or "?", key[1], scaled(COVER_W), scaled(COVER_H))
        # the facts under the name
        text, role = facts_line(self._detected) if picked and repack else ("", 'muted')
        self.facts.setText(text)
        self.facts.setStyleSheet("" if role == 'muted' else f"color: {P[role]};")
        self.facts.setVisible(bool(text))
        self.btn_room.setVisible(bool(text) and self._room_need() is not None)
        # the rail
        rail = self.steps
        if not picked:
            for i in range(4):
                rail.set_state(i, 'off')
            rail.current = 0
        else:
            rail.set_state(0, 'done')
            if self._checking:
                rail.set_state(1, 'busy', "Looking it over…")
                rail.set_state(2, 'off')
                rail.current = 1
            else:
                if self._hv and self._verdict != 'danger':
                    rail.set_state(1, 'danger', "Won't run on Proton")
                elif self._verdict in ('ok', 'warn', 'danger'):
                    rail.set_state(1, self._verdict, {'ok': "Looks safe", 'warn': "Check this",
                                                      'danger': "Looks tampered"}[self._verdict])
                else:
                    rail.set_state(1, 'off')
                rail.set_state(2, 'current')
                rail.current = 2
            rail.set_state(3, 'off')
        # the button
        blocked = (self._verdict == 'danger' or self._hv) and not self.safety_ok.isChecked()
        if not repack:
            go = "Add game"
        elif self._detected.get('update'):
            go = "Install update"
        elif self._detected.get('installed'):
            go = "Install on top"
        else:
            go = f"Install {name}" if picked and name else "Install"
        self._go_text = go
        self._set_elided(self.btn_go, go, max(0, self.panel.width() - 2 * SP['4'] - scaled(48)))
        self.btn_go.setEnabled(picked and not blocked)
        # the footer
        admin = not has('proton') and not (self._kind == 'import' and Path(folder).is_dir())
        foot = footer_line(self._detected if repack else {}, admin and picked)
        self.footer.setText(foot)
        self.footer.setVisible(picked and bool(foot))
        # the fold's count
        n = FOLD_ITEMS + (1 if has('proton') else 0)
        on = sum(sw.isChecked() for sw in (self.verify, self.import_save, self.skipmem,
                                           self.skipdisk)) + (1 if self.deps.text().strip() else 0)
        self.more.set_summary(f"{n} more" + (f" · {on} on" if on else ""))

    def _pick_appid(self, folder: str):
        """The Steam appid of the picked repack: what `--detect` said, else its
        card's (a download grabbed from Deals)."""
        if self._detected.get('appid'):
            return self._detected['appid']
        card = next((b for b in self.ready_group.buttons() if b.path == folder), None)
        return getattr(card, 'appid', None)

    def _set_cover(self, lab: QLabel, name: str, appid, w: int, h: int):
        """The cover on `lab` if it's in the cache (decoded off the GUI
        thread), else the placeholder; asking for it starts getting it."""
        path = self.covers.get(name, appid)
        pm = None
        if path:
            pm = ART.peek(path, w, h, screen=True)
            if pm is None:
                ART.request(path, w, h, self.covers.decoded, screen=True)
        lab.setPixmap(pm or placeholder_pixmap(name, w, h))

    def _paint_covers(self):
        """A cover arrived or was decoded: paint every cover still on the page
        (never a widget kept from before, the page asks again)."""
        if self._card_w:
            for i in range(self.scan_flow.count()):
                card = self.scan_flow.itemAt(i).widget()
                if getattr(card, 'art', None) is not None:
                    self._fit_card(card)
        for row in self._dl_rows.values():
            row.paint(self._set_cover)
        key = getattr(self, '_cover_key', None)
        if key:
            self._set_cover(self.cover, key[0] or "?", key[1], scaled(COVER_W), scaled(COVER_H))

    def open(self, config, mode: str | None = None):
        sgdb = bool(config.get('api_key'))
        if sgdb != self.covers.sgdb:
            self.covers.sgdb = sgdb
            self._paint_covers()
        self.set_repacks(config.get('repacks', True))
        self._sync_base()
        self.set_mode(mode or ('repack' if self._repacks else 'game'))
        self.steam.setChecked(config.get('steam', True))
        self.heroic.setChecked(config.get('heroic', True) and has('heroic'))
        self.desktop.setChecked(config.get('desktop', True))
        self.silent.setChecked(config.get('unattended', True))
        self.show_base_warnings(config.get('install_base') or INSTALL_BASE_DEFAULT)
        if not self._repacks:
            return
        clear_layout(self.scan_list)
        clear_layout(self.scan_flow)
        for _ in range(3):                     # stand-ins until the scan answers
            sk = QFrame()
            sk.setObjectName("SkeletonCard")
            sl = QVBoxLayout(sk)               # the pieces of a real card, so it is as tall
            sl.setContentsMargins(*[SP['2_5']] * 4)
            sl.setSpacing(SP['1'])
            sk.spacer = QWidget()
            sl.addWidget(sk.spacer)
            sl.addWidget(label(" ", "ChoiceTitle"))
            sl.addWidget(label(" ", "ChoiceNote"))
            self.scan_flow.addWidget(sk)
            self._fit_card(sk)
        self.ready_count.setText("")
        self.btn_all.setVisible(False)
        self.ready_head.setVisible(True)
        cli_json(['--scan', '--json'], self._scanned, 120000)

    def show_base_warnings(self, base: str):
        warns = platform.install_base_warnings(Path(base))
        self.base_note.setText(f"Games install to {base}: " + "; ".join(warns) + ". Pick a "
                               "plain folder on a local drive (e.g. D:\\Games) in Settings → "
                               "Installing games." if warns else "")
        self.base_note.setVisible(bool(warns))

    def _scanned(self, data, err):
        try:
            clear_layout(self.scan_list)
            clear_layout(self.scan_flow)
        except RuntimeError:
            return
        if data is None:                       # say why the list is empty
            self.ready_head.setVisible(False)
            self._fresh = []
            self.scan_list.addWidget(label(f"Couldn't look for repacks — {err or 'unknown error'}. "
                                           "Pick a folder with Browse instead.", "Muted",
                                           wrap=True))
            return
        dirs = (data or {}).get('scan_dirs') or []
        # Only what can be installed now: finished, and not installed yet
        # (or a different release of an installed game).
        self._fresh = [c for c in (data or {}).get('candidates', []) if c.get('complete', True)
                       and (not c.get('installed') or c.get('update_for'))]
        self.ready_head.setVisible(bool(self._fresh))
        self.ready_head.setToolTip("\n".join(dirs))
        self.ready_count.setText(f"{len(self._fresh)} in your repack folders")
        self.btn_all.setText(f"Install all {len(self._fresh)}")
        self.btn_all.setVisible(len(self._fresh) > 1)
        for c in self._fresh:
            card = self._repack_card(c)
            self.scan_flow.addWidget(card)
            self._fit_card(card)
        if not self._fresh:
            self.scan_list.addWidget(label("Nothing ready yet. Finished downloads show up "
                                           "here.", "Muted", wrap=True))
            return
        if self._mode == 'repack' and self._repacks and not self.folder.text().strip() \
                and not self.name.text().strip() and self._kind is None:        # the newest one is ready to go
            newest = max(self._fresh, key=lambda c: c.get('mtime') or 0)
            self._pick(newest['path'], newest['name'])

    def _repack_card(self, c: dict) -> "ChoiceCard":
        """A ready repack as a game card: stand-in art (marked while it's the
        pick), its name, its size and age, and a note when it's an update."""
        card = ChoiceCard(c['name'])
        card.path = c['path']
        card.title_text = c['name']
        card.appid = c.get('appid')
        card.setFixedWidth(self._card_w or 200)
        card.art = QLabel()
        pill = QLabel("Selected", card.art)
        pill.setObjectName("OvPill")
        pill.setProperty('state', 'on')
        pill.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        al = QVBoxLayout(card.art)
        al.setContentsMargins(SP['2'], SP['2'], SP['2'], SP['2'])
        al.addStretch(1)
        al.addWidget(pill, 0, Qt.AlignmentFlag.AlignLeft)
        pill.setVisible(False)
        card.toggled.connect(pill.setVisible)
        card.add(card.art)
        card.add(ElideLabel(c['name'], "ChoiceTitle"))
        when = fmt_day(c.get('mtime'))
        line = f"{fmt_size(c.get('size_bytes')) or '?'}  ·  repack" + (f" from {when}" if when
                                                                      else "")
        card.add(label(line, "ChoiceNote"))
        if c.get('update_for'):
            warn = label("Update for an installed game", "ChoiceWarn")
            card.add(warn)
        card.setToolTip(c['path'])
        card.clicked.connect(lambda _=False, p=c['path'], n=c['name']: self._pick(p, n))
        self.ready_group.addButton(card)
        return card

    def set_downloads(self, rows: list[dict], cards: list[dict] | None = None):
        """The torrents added from Nexus, as compact rows. `cards` are the
        poll's pipeline cards: a row says what the Downloads page says for
        its card. Rows are kept between polls (by hash), so a poll only
        changes their text, and the covers aren't asked for again."""
        by_hash = {c.get('hash'): c for c in cards or ()}
        shown = [r for r in rows if r.get('hash') and not r.get('installed') and not r.get('gone')]
        for h in [h for h in self._dl_rows if h not in {r['hash'] for r in shown}]:
            row = self._dl_rows.pop(h)
            self.dl_list.removeWidget(row)
            row.hide()
            row.deleteLater()
        for h, want in list(self._auto_want.items()):     # the poll caught up
            if any(r['hash'] == h and bool(r.get('auto_install')) == want for r in shown):
                del self._auto_want[h]
        for i, r in enumerate(shown):
            h = r['hash']
            row = self._dl_rows.get(h)
            if row is None:
                row = self._dl_rows[h] = DownloadRow(h, self._chip(
                    "Installs when done", "Install when it finishes",
                    "Install this when it has downloaded"))
                row.chip.toggled.connect(lambda on, hh=h: self._flip_auto(hh, on))
                self.dl_list.insertWidget(i, row)
            row.set(r, by_hash.get(h), self._auto_want.get(h))
            row.paint(self._set_cover)
        self.dl_box.setVisible(bool(shown))

    def _flip_auto(self, h: str, on: bool):
        row = self._dl_rows.get(h)
        if row is None or row.syncing:                    # a poll set it, not the user
            return
        self._auto_want[h] = on
        row.show_auto(on)
        self.auto_install.emit(h, on)

    def auto_install_failed(self, h: str):
        """The CLI said no: the toggle goes back to what the poll last said."""
        self._auto_want.pop(h, None)
        row = self._dl_rows.get(h)
        if row is not None:
            row.show_auto(row.auto)

    def _pick(self, path, name=None):
        if not self._repacks:                  # a dropped folder: just a game folder then
            return self.pick_import(path)
        if self._mode != 'repack':
            self.set_mode('repack')
        self._import, self._kind = None, None
        self._reset_look()
        self.folder.setText(path)
        card = next((b for b in self.ready_group.buttons() if b.path == path), None)
        if card is None:
            self._uncheck_ready()              # a folder Browse found: no card is it
        else:
            card.setChecked(True)
        self._detected = {}
        self._end_name(keep=False)
        self.name.clear()
        self.name.setPlaceholderText(name or '')
        self._sync_panel()
        self._check_now()
        self._safety_check()

    def _safety_check(self, clamav: bool = False):
        folder = self.folder.text().strip()
        self._reset_look()
        self.btn_clam.setVisible(False)
        if not folder:
            self._sync_panel()
            return
        self._checking = True
        if clamav:                               # the findings stay; ClamAV is slow
            self.safety.setText("Scanning with ClamAV…")
            self.safety.setStyleSheet(f"color: {P['muted']};")
            self.safety.setVisible(True)
        self._sync_panel()
        cli_json(['--check-repack', folder, '--json'] + (['--clamav'] if clamav else []),
                 lambda r, _e, f=folder: self._safety_done(f, r or {}), 900000)

    def _safety_done(self, folder, r):
        try:
            if folder != self.folder.text().strip():
                return
        except RuntimeError:
            return
        self._checking = False
        v = r.get('verdict')
        if not v:
            self._reset_look()
            self._sync_panel()
            return
        head = {'ok': "Looks like a normal FitGirl repack.",
                'warn': "Some things look unusual — check them before installing:",
                'danger': "This repack looks tampered with. Don't install it unless you're "
                          "sure:"}[v]
        items = [f"<br>• <b>{html.escape(f['file'])}</b>: {html.escape(f['why'])}"
                 for f in r.get('findings') or []
                 if f['level'] != 'info' or v == 'ok' or f.get('hv')]
        clam = r.get('clamav') or {}
        clam_ok = bool(clam.get('available') and not clam.get('infected')
                       and not clam.get('error'))
        # A hypervisor-bypass repack can't run under Proton: installing it
        # takes the same tick as a tampered one (both pass --ignore-safety).
        hv_here = bool(r.get('hypervisor')) and has('proton')
        danger = v == 'danger' or hv_here
        self._verdict, self._hv = v, hv_here
        self._safety_info = None
        if v != 'ok' or clam_ok or hv_here:      # a clean look needs no words under the rail
            if v == 'ok' and hv_here:
                head = "This repack can't run under Proton:"
            self._safety_info = {
                'head': head if v != 'ok' or hv_here else "",
                'items': items if v != 'ok' or hv_here else [],
                'tail': "<br>ClamAV found nothing." if clam_ok else "",
                'role': {'ok': 'success', 'warn': 'warning', 'danger': 'danger'}[v]
                        if not (hv_here and v == 'ok') else 'danger'}
        self._show_all = False
        self._render_safety()
        self.btn_clam.setVisible(bool(r.get('clamav_available')) and not clam.get('available'))
        self.safety_ok.setText("I know it won't run under Proton — install anyway"
                               if hv_here and v != 'danger' else
                               "I've looked at it — install anyway")
        self.safety_ok.setChecked(False)
        self.safety_ok.setVisible(danger and self._mode == 'repack')
        self._sync_panel()

    def _browse_installer(self):
        f, _ = QFileDialog.getOpenFileName(self, "Select a game installer", str(HOME / 'Downloads'),
                                           "Windows installers (*.exe *.msi *.EXE *.MSI)")
        if f:
            self.pick_import(f)

    def _browse_game_folder(self):
        d = QFileDialog.getExistingDirectory(self, "Select the game's folder",
                                             str(HOME / 'Downloads'))
        if d:
            self.pick_import(d)

    def _browse_exe(self):
        f, _ = QFileDialog.getOpenFileName(self, "Pick the game's .exe", str(HOME),
                                           "Windows programs (*.exe *.EXE)")
        if f:
            self.pick_exe(f)

    def pick_exe(self, path: str):
        """A game another launcher installed: added where it is (--add-exe)."""
        self.pick_import(path)
        self._kind = 'exe'
        self.name.setPlaceholderText(import_name_guess(str(Path(path).parent)))
        pfx = wine_prefix_of(path) if has('proton') else None
        self.in_prefix.setText(f"Run it in the Wine prefix it's in ({pfx})" if pfx else "")
        self.in_prefix.setVisible(bool(pfx))
        self.picked.setText(f"Adds {Path(path).name} where it is: nothing is copied, and "
                            "removing it from Nexus later leaves the game alone.")
        self.picked.setVisible(True)
        self._sync_panel()

    def pick_import(self, path: str):
        """Any other game: no repack checks; the CLI names it (editable)."""
        if self._mode != 'game':
            self.set_mode('game')
        self._reset_look()
        self.folder.setText(path)
        self._import, self._kind = path, 'import'
        self.picked.setText(f"Adds {Path(path).name}.")
        self.picked.setVisible(True)
        self.in_prefix.setVisible(False)
        self._detected = {}
        self._end_name(keep=False)
        self.name.clear()
        self.name.setPlaceholderText(import_name_guess(path))
        self.warning.setVisible(False)
        self.btn_clam.setVisible(False)
        self._sync_panel()

    def _browse(self):
        d = QFileDialog.getExistingDirectory(self, "Select repack folder", str(HOME / 'Downloads'))
        if d:
            self._pick(d)

    def _check(self):
        """Typing a name: ask the CLI (in the background) once typing pauses."""
        if not hasattr(self, '_check_timer'):
            self._check_timer = QTimer(self)
            self._check_timer.setSingleShot(True)
            self._check_timer.setInterval(250)
            self._check_timer.timeout.connect(self._check_now)
        self._check_timer.start()

    def _check_now(self):
        """What the folder would install as (name, slug, already installed,
        a new release), from `--detect` — the CLI's own slug logic."""
        folder = self.folder.text().strip()
        if not folder:
            self.warning.setVisible(False)
            return
        name = self.name.text().strip()
        cli_json(['--detect', folder, *(['--name', name] if name else [])],
                 lambda info, _err, want=(folder, name): self._detected_now(want, info or {}),
                 15000)

    def _detected_now(self, want, info):
        try:
            if want != (self.folder.text().strip(), self.name.text().strip()):
                return                             # an answer for an older folder/name
        except RuntimeError:
            return
        self._detected = info
        if not want[1] and not self.name.placeholderText():
            self.name.setPlaceholderText(info.get('name') or '')
        if info.get('update'):
            self.warning.setText(f"This is a new release of {info.get('name')}. Installing it "
                                 f"updates the game in place; saves and settings stay.")
        elif info.get('installed'):
            self.warning.setText(f"{info.get('name')} is already installed. Installing again "
                                 f"reuses its prefix — useful for an update or DLC repack.")
        self.warning.setVisible(bool(info.get('installed')))
        self._sync_panel()

    def _room_need(self) -> tuple[str, int, int] | None:
        """(where, short by, incoming) when the picked repack won't fit
        (facts_line's danger), else None. Where: the install base, not the
        game's folder (base/slug), which on a reinstall can be a btrfs
        subvolume with a drive id of its own."""
        info = self._detected or {}
        size, orig, free = (info.get(k) for k in ('size_bytes', 'original_bytes', 'free_bytes'))
        where = info.get('install_dir')
        if not (size and free is not None and free < size and where):
            return None
        need = max(size, orig or 0)
        return str(Path(where).parent), need - free, need

    def _make_room(self):
        need = self._room_need()
        if need is not None:
            self.make_room.emit(*need)

    def _go(self):
        """The Install button: submit, with `_from_panel` set while it goes
        out (the window skips the admin note then: the footer said it)."""
        self._from_panel = True
        try:
            self._submit_pick()
        finally:
            self._from_panel = False
        if self.folder.text().strip() and self._mode == 'repack':
            self.steps.set_state(2, 'done')
            self.steps.set_state(3, 'current')
            self.steps.current = 3

    def _submit_pick(self):
        folder = self.folder.text().strip()
        if not folder:
            self.warning.setText("Pick a repack folder first." if self._mode == 'repack' else
                                 "Pick what to add first.")
            self.warning.setVisible(True)
            return
        name = self.name.text().strip()
        if getattr(self, '_import', None) == folder and self._kind == 'exe':
            cmd = self._command(folder, name, imported=True, exe=True)
            self.submit.emit(cmd, name or self.name.placeholderText() or Path(folder).stem, '')
            return
        if getattr(self, '_import', None) == folder:
            cmd = self._command(folder, name, imported=True)
            self.submit.emit(cmd, name or self.name.placeholderText() or Path(folder).name, '')
            return
        cmd = self._command(folder, name)
        if self.safety_ok.isVisible() and self.safety_ok.isChecked():
            cmd.append('--ignore-safety')
        shown = name or self.name.placeholderText() or Path(folder).name
        self.submit.emit(cmd, shown, '' if name else self._detected.get('slug') or '')

    def _install_all(self):
        for c in list(getattr(self, '_fresh', [])):
            self.submit.emit(self._command(c['path'], ''), c['name'], c.get('slug') or '')

    def _command(self, folder: str, name: str, imported: bool = False,
                 exe: bool = False) -> list[str]:
        """The install command line for the options on this page. Steam never
        holds it up: the shortcut is added afterwards, once Steam is closed.
        `imported`: any other game (--import), which has no repack checks;
        with `exe`, one that's installed already (--add-exe)."""
        cmd = ([*CLI, "--add-exe", folder] if exe else
               [*CLI, "--import", folder] if imported else [*CLI, folder]) + \
            ["--yes", "--log", "--defer-steam"]
        if name:
            cmd += ["--name", name]
        if exe and self.in_prefix.isVisible() and self.in_prefix.isChecked():
            cmd.append("--in-prefix")
        if not exe and not self.silent.isChecked():
            cmd.append("--interactive")
        deps = self.deps.text().strip()
        if deps:
            cmd += ["--deps", deps]
        for box, flag in ((self.verify, "--verify"), (self.skipmem, "--skip-mem-check"),
                          (self.skipdisk, "--skip-disk-check"),
                          (self.import_save, "--import-save"),
                          (self.use_base, "--use-base-profile")):
            if imported and flag != "--use-base-profile":
                continue
            if box.isChecked():
                cmd.append(flag)
        for box, flag in ((self.steam, "--no-steam"), (self.heroic, "--no-heroic"),
                          (self.desktop, "--no-desktop"), (self.artwork, "--no-artwork")):
            if not box.isChecked():
                cmd.append(flag)
        return cmd


# Siblings, imported last: they import this module too, and every use
# below is inside a function, so the cycle resolves at call time.
from .jobs import cli_json  # noqa: E402
from .art import ART, placeholder_pixmap  # noqa: E402
from .covers import CoverSource  # noqa: E402
from .details import ElideLabel  # noqa: E402
from .setup import ChoiceCard  # noqa: E402
from .widgets import (clear_layout, FlowLayout, glyph_pixmap, label, plain_label,
    icon_label)  # noqa: E402
from .details import Disclosure  # noqa: E402
from .baseprofile import base_chips, chip_label  # noqa: E402
from .settings import SettingRow, Switch  # noqa: E402
