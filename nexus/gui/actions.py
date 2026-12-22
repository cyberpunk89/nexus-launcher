"""The game menu: every per-game action, the action sheet, trailers."""

import html
from typing import NamedTuple

from PyQt6.QtCore import pyqtSignal, QEvent, QSize, Qt, QUrl
from PyQt6.QtGui import QColor, QFont, QFontMetrics, QIcon, QPainter
from PyQt6.QtWidgets import (QFrame, QHBoxLayout, QMenu, QPushButton, QScrollArea, QSizePolicy,
    QStyle, QStyleOptionButton, QStylePainter, QVBoxLayout, QWidget)

from ..features import has
from .common import COLLECTION_NAMES
from .gameinfo import dlc_wanted
from .overlay import Overlay
from .motion import crossfade
from .theme import collection_look, G, MS, P, SP


NOTE_KINDS = {'new': "New", 'improved': "Improved", 'fixed': "Fixed"}   # What's new groups


class GameAction(NamedTuple):
    """One per-game action, rendered as a QMenu item (mouse/keyboard) or an
    ActionSheet row (controller, Theatre). `key` is what on_game_action runs."""
    key: str
    label: str
    section: str = ''
    checked: bool | None = None        # a toggle: shown ticked / unticked
    enabled: bool = True
    danger: bool = False
    desk: bool = False                 # opens on the desktop: leaves Theatre
    sub: str = ''                      # a submenu in the QMenu (Wine tools)


# The sheet's row icons (the QMenu stays text-only, like any desktop menu).
ACTION_GLYPHS = {'launch': 'play', 'open-folder': 'folder', 'settings': 'settings',
                 'refetch-art': 'image', 'restore-saves': 'save', 'backup-saves': 'save',
                 'set-proton': 'proton', 'check-integrity': 'shield',
                 'tool:kill': 'stop', 'view-log': 'log', 'steam-page': 'steam',
                 'steam-props': 'settings', 'steam-verify': 'shield', 'protongen': 'tune',
                 'follow-base': 'tune', 'discard-incomplete': 'trash',
                 'install-update': 'download', 'repack-page': 'update', 'verify-files': 'shield',
                 'pause-toggle': 'timer', 'benchmark': 'system',
                 'rename-local': 'pencil', 'rename-reset': 'reset',
                 'artwork': 'image', 'hide': 'eye_off', 'uninstall': 'trash',
                 'steam-uninstall': 'trash', 'col-new': 'plus', 'move': 'arrow_right',
                 'snapshots': 'history', 'stage-pin': 'pin', 'stage-unpin': 'pin_off',
                 'gog-galaxy': 'external', 'epic-launcher': 'external', 'dlc': 'puzzle'}


def action_glyph(a: 'GameAction') -> str:
    if a.key == 'favorite':
        return G['star' if a.checked else 'star_outline']
    if a.key == 'launch' and a.label.startswith(("Install", "Waiting", "Download", "Resume")):
        return G['download']
    if a.checked is not None and a.key != 'hide':  # In Steam / In Heroic
        return G['check_circle' if a.checked else 'plus']
    if a.key.startswith('tool:') and a.key != 'tool:kill':
        return G['wine']
    return G[ACTION_GLYPHS.get(a.key, 'more')]


# Desktop-only things nobody wants from the couch: file managers, Wine's
# own dialogs, another app. Not offered in Theatre at all.
COUCH_SKIP = ('open-folder', 'protongen', 'tool:', 'backup-saves', 'set-proton')

# Actions that need a Linux-only feature (features.has), by key or key prefix.
NEEDS_FEATURE = {'add-heroic': 'heroic', 'remove-heroic': 'heroic',
                 'follow-base': 'launch_profiles', 'protongen': 'protongen',
                 'restore-saves': 'save_backup', 'backup-saves': 'save_backup',
                 'set-proton': 'proton', 'benchmark': 'perf',
                 'tool:': 'proton', 'pause-toggle': 'pause',
                 'add-sunshine': 'sunshine', 'remove-sunshine': 'sunshine',
                 'check-integrity': 'proton', 'snapshots': 'btrfs'}


def _supported(key: str) -> bool:
    return all(has(f) for k, f in NEEDS_FEATURE.items()
               if key == k or (k.endswith(':') and key.startswith(k)))


# Actions that change a game's files or registration: not while a job is
# already doing that (busy), and the ones that rewrite what a running game is
# using not while it plays.
NOT_WHILE_BUSY = ('install-update', 'discard-incomplete', 'add-steam', 'remove-steam',
                  'add-heroic', 'remove-heroic', 'follow-base', 'restore-saves',
                  'check-integrity', 'verify-files', 'dlc', 'tool:winecfg', 'tool:regedit',
                  'tool:winetricks', 'uninstall', 'move', 'backup-saves', 'set-proton')
NOT_WHILE_PLAYING = ('install-update', 'restore-saves', 'backup-saves', 'uninstall',
                     'steam-verify', 'verify-files', 'dlc',
                     'steam-uninstall', 'tool:winetricks', 'benchmark', 'move')


# The menu's shape (w-27): the everyday actions at the top level, the rest in
# a few named submenus (the controller sheet shows them as headed groups).
ADD_TO = "Add to"
MAINTENANCE = "Maintenance"
_ADD_TO = {'add-steam', 'remove-steam', 'add-heroic', 'remove-heroic', 'add-sunshine',
           'remove-sunshine'}
_MAINTENANCE = {'follow-base', 'refetch-art', 'restore-saves', 'backup-saves', 'set-proton',
                'check-integrity', 'verify-files', 'snapshots', 'dlc',
                'move', 'benchmark', 'view-log', 'steam-props', 'steam-verify', 'protongen',
                'rename-local', 'rename-reset', 'artwork'}
# Top-level group order: play, favourite/hidden, the submenus, uninstall last.
_ORDER = {'play': 0, 'stage': 0.5, 'prefs': 1, "Collections": 2, ADD_TO: 3, MAINTENANCE: 4,
          "Wine tools": 5, 'danger': 6}


def _grouped(out: list['GameAction']) -> list['GameAction']:
    """Put each action in its submenu, then order the groups (stable)."""
    res = []
    for a in out:
        if not a.sub and a.key in _ADD_TO:
            a = a._replace(sub=ADD_TO)
        elif not a.sub and a.key in _MAINTENANCE:
            a = a._replace(sub=MAINTENANCE)
        elif a.key == 'steam-page':
            a = a._replace(section='play')      # opening it in Steam is everyday
        res.append(a)
    n = {g: sum(a.sub == g for a in res) for g in (ADD_TO, MAINTENANCE)}
    res = [a._replace(sub='') if n.get(a.sub) == 1 else a for a in res]   # no 1-item menus
    return sorted(res, key=lambda a: _ORDER.get(a.sub or a.section, 4))


def _gate_actions(game: dict, out: list['GameAction']) -> list['GameAction']:
    playing = game.get('playing') or game.get('launching')
    busy = game.get('busy')
    res = []
    for a in out:
        why = ("not while it's running" if playing and a.key in NOT_WHILE_PLAYING else
               "busy — a job is running" if busy and a.key in NOT_WHILE_BUSY else '')
        res.append(a._replace(enabled=False, label=f"{a.label}  ·  {why}") if why else a)
    return res


def game_actions(game: dict, theatre: bool = False, stage: str | None = None) -> list[GameAction]:
    """Every action for one game. What's offered depends on who owns it:
    Nexus installs get everything; Steam/Heroic games get launcher shortcuts
    (their launcher manages files and updates). `stage` ('pin' or 'unpin',
    from the desk Stage's ⋮ only, w-90) adds Pin to Stage / Unpin from Stage
    in a section of its own after Play."""
    out = _game_actions(game, theatre)
    if stage in ('pin', 'unpin') and not theatre:
        a = GameAction(f'stage-{stage}', "Pin to Stage" if stage == 'pin' else "Unpin from Stage",
                       'stage')
        at = next((i for i, x in enumerate(out) if _ORDER.get(x.sub or x.section, 4) > 0.5),
                  len(out))
        out.insert(at, a)
    return out


def _game_actions(game: dict, theatre: bool) -> list[GameAction]:
    src = game.get('source', 'nexus')
    A = GameAction
    if game.get('incomplete'):          # a cancelled or failed install: finish or drop it
        out = [A('launch', play_label(game), 'play', enabled=play_enabled(game)),
               A('open-folder', "Open game folder", 'play'),
               A('discard-incomplete', "Discard unfinished install", 'danger', danger=True)]
        return _gate_actions(game, [a for a in out
                                    if not (theatre and a.key.startswith(COUCH_SKIP))])
    out = [A('launch', play_label(game), 'play', enabled=play_enabled(game)),
           A('open-folder', "Open game folder", 'play')]
    store_up = game.get('store_update')                 # the store's newer build
    if src == 'nexus' and game.get('repack_update'):
        out.insert(1, A('install-update', "Install update", 'play'))
    elif src == 'nexus' and store_up:
        version = store_up.get('version')
        out.insert(1, A('install-update', f"Update to {version}" if version else "Install update",
                        'play'))
    elif src == 'nexus' and (game.get('repack_online') or {}).get('url'):
        out.insert(1, A('repack-page', "See the update on FitGirl", 'play'))
    kept = game.get('managed_by')       # another launcher (Heroic) keeps this copy (w-233)
    theirs = game.get('prefix_theirs')  # and its prefix: Proton and prefix tweaks stay its own
    if src == 'nexus':
        out += [A('settings', "Game settings…", 'play', desk=True),
                A('remove-steam' if game.get('steam') else 'add-steam', "In Steam",
                  'stores', checked=bool(game.get('steam'))),
                *([] if kept else [
                    A('remove-heroic' if game.get('heroic') else 'add-heroic', "In Heroic",
                      'stores', checked=bool(game.get('heroic')))]),
                *([] if theirs else [A('follow-base', "Use my base profile", 'tools'),
                                     A('set-proton', "Proton version…", 'tools')]),
                A('refetch-art', "Re-fetch artwork", 'tools'),
                A('backup-saves', "Back up saves now", 'tools'),
                A('restore-saves', "Restore save backup", 'tools'),
                *([] if kept else [
                    A('verify-files', "Verify and repair files", 'tools') if game.get('store_spec')
                    else A('check-integrity', "Check file integrity", 'tools')]),
                *([A('dlc', "DLC…", 'tools')] if dlc_wanted(game) else []),
                *([A('snapshots', "Snapshots (undo an update)…", 'tools', desk=True),
                   A('move', "Move to another drive…", 'tools', desk=True)]
                  if game.get('owned_dir') else []),
                A('benchmark', "Benchmark run (MangoHud log)", 'tools', desk=True),
                A('tool:winecfg', "winecfg — Wine settings", 'tools', sub="Wine tools"),
                A('tool:regedit', "regedit — registry editor", 'tools', sub="Wine tools"),
                *([] if theirs else [
                    A('tool:winetricks', "winetricks", 'tools', sub="Wine tools")]),
                A('tool:kill', "Stop everything in the prefix", 'kill', sub="Wine tools"),
                A('view-log', "View log", 'tools', desk=True)]
    if src == 'nexus' and game.get('playing'):
        out.insert(1, A('pause-toggle', "Pause or resume", 'play'))
    if 'sunshine' in game and is_installed(game):       # streaming, next to the stores
        at = next((i + 1 for i, a in enumerate(out) if a.section == 'stores'), len(out))
        out.insert(at + (1 if src == 'nexus' else 0),
                   A('remove-sunshine' if game['sunshine'] else 'add-sunshine', "In Sunshine",
                     'stores', checked=bool(game['sunshine'])))
    if src == 'gog' and not is_installed(game) \
            and str(game.get('install_url') or '').startswith('goggalaxy://'):
        out.insert(1, A('gog-galaxy', "Open in GOG Galaxy", 'play', desk=True))  # Install: Nexus's
    if src == 'epic' and not is_installed(game) \
            and str(game.get('install_url') or '').startswith('com.epicgames.launcher://'):
        out.insert(1, A('epic-launcher', "Open in Epic Games Launcher", 'play', desk=True))
    if src == 'steam':
        out += [A('steam-page', "Open in Steam", 'tools'),
                A('steam-props', "Steam properties…", 'tools'),
                A('steam-verify', "Verify game files", 'tools'),
                A('protongen', "Tune in protongen", 'tools'),
                # Its saves are in Steam's compatdata (Proton), found through the Ludusavi index (w-248)
                *([A('backup-saves', "Back up saves now", 'tools'),
                   A('restore-saves', "Restore save backup", 'tools')] if has('compatdata') else [])]
    if src != 'nexus':                    # a repack is renamed for real, in Game settings
        out.append(A('rename-local', "Rename in library…", 'tools'))
        if game.get('store_name'):
            out.append(A('rename-reset', f"Use the store's name ({game['store_name']})", 'tools'))
    out += [A('artwork', "Change artwork…", 'tools', desk=True),
            A('favorite', "Favourite", 'prefs', checked=bool(game.get('favorite'))),
            A('hide', "Hidden from library", 'prefs', checked=bool(game.get('hidden')))]
    mine = game.get('collections') or ()
    out += [A(f'col:{n}', n, 'prefs', checked=n in mine, sub="Collections")
            for n in COLLECTION_NAMES]
    out.append(A('col-new', "New collection…", 'prefs', sub="Collections"))
    if theatre and game.get('playing'):  # the game page's Play became Resume
        out.append(A('quit-game', "Quit game", 'danger', danger=True))
    if src == 'nexus':
        out.append(A('uninstall', "Uninstall…", 'danger', danger=True, desk=True))
    elif src == 'steam':
        out.append(A('steam-uninstall', "Uninstall in Steam…", 'danger', danger=True))
    if not is_installed(game):           # nothing on disk yet: install, or tidy up
        out = [a for a in out if a.key in ('launch', 'steam-page', 'gog-galaxy', 'epic-launcher', 'artwork',
                                            'favorite', 'hide', 'col-new')
               or a.key.startswith('col:')]
    if theatre:
        out = [a for a in out if not a.key.startswith(COUCH_SKIP)]
    return _gate_actions(game, _grouped([a for a in out if _supported(a.key)]))


def build_game_menu(parent: QWidget, game: dict, act, stage: str | None = None) -> QMenu:
    """`act(name, game)` runs an action. The mouse/keyboard rendering of
    game_actions(): the tile's ⋮ button, right-click, the list view and the
    details panel (a controller gets ActionSheet instead). `stage` as in
    game_actions (the Stage's ⋮)."""
    m = QMenu(parent)
    subs: dict[str, QMenu] = {}
    last = {}                                  # menu -> last section seen in it
    for a in game_actions(game, stage=stage):
        target = m
        if a.sub:
            if a.sub not in subs:
                subs[a.sub] = m.addMenu(a.sub)
            target = subs[a.sub]
        prev = last.get(id(target))
        if prev is not None and prev != a.section:
            target.addSeparator()
        last[id(target)] = a.section
        qa = target.addAction(amp(a.label))
        qa.setEnabled(a.enabled)
        if a.checked is not None:
            qa.setCheckable(True)
            qa.setChecked(a.checked)
        if a.key == 'launch':
            f = qa.font()
            f.setWeight(QFont.Weight.DemiBold)
            qa.setFont(f)
        if a.key.startswith('col:') and (look := collection_look(a.key[4:])):
            # Fusion draws no tick on an action with an icon: a ticked one
            # shows a tick in the collection's colour, the others its icon.
            role = look[1] if look[1] != 'subtext' else 'accent'
            qa.setIcon(QIcon(glyph_pixmap(G['check'], P[role], 16) if a.checked
                             else glyph_pixmap(look[0], P[look[1]], 16)))
        qa.triggered.connect(lambda _=False, k=a.key: act(k, game))
    return m


class SheetRow(QPushButton):
    """A sheet's row: never wider than the sheet. A QPushButton asks for its
    whole text's width, which pushed the scroll host past the panel and
    clipped the wrapped lines above it; a long text is drawn elided instead,
    the whole of it in the tooltip. text() stays the whole text (callers and
    tests read it; Windows fonts are wider, so eliding the text itself broke
    them on the VM). `full` is the text as given."""

    def __init__(self, text: str):
        super().__init__(amp(text))
        self.full = text
        self.setObjectName("SheetRow")
        self.setSizePolicy(QSizePolicy.Policy.Ignored, self.sizePolicy().verticalPolicy())

    def minimumSizeHint(self):
        return QSize(0, super().minimumSizeHint().height())

    def _shown(self) -> str:
        # the room the text has: the row less its icon, the gap, padding and border
        room = self.width() - self.iconSize().width() - 2 * SP['3'] - SP['2'] - 4
        return QFontMetrics(self.font()).elidedText(self.full, Qt.TextElideMode.ElideRight,
                                                    max(0, room))

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        self.setToolTip(self.full if self._shown() != self.full else "")

    def paintEvent(self, ev):
        opt = QStyleOptionButton()
        self.initStyleOption(opt)
        opt.text = amp(self._shown())
        QStylePainter(self).drawControl(QStyle.ControlElement.CE_PushButton, opt)


class ActionSheet(Overlay):
    """The game menu for a controller: a panel of big rows sliding over a
    dimmed page. D-pad moves, A runs, B or X closes. Used wherever a pad is
    driving, and always in Theatre — never the desktop right-click menu."""
    chosen = pyqtSignal(str, dict)
    closed = pyqtSignal()

    def __init__(self, parent: QWidget, scale: float = 1.0):
        super().__init__(parent)
        self.setObjectName("SheetScrim")
        self.scale = scale
        self.game: dict = {}
        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addStretch()
        self.panel = QFrame()
        self.panel.setObjectName("Sheet")
        self.panel.setFixedWidth(int(400 * scale))
        outer.addWidget(self.panel)
        lay = QVBoxLayout(self.panel)
        m = int(SP['5'] * scale)
        lay.setContentsMargins(m, m, m, m)
        lay.setSpacing(int(SP['1'] * scale))
        self.title = label("", "SheetTitle", wrap=True)
        lay.addWidget(self.title)
        self.sub = label("", "Muted", wrap=True)
        lay.addWidget(self.sub)
        lay.addSpacing(int(SP['3'] * scale))
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        host = QWidget()
        self.rows = QVBoxLayout(host)
        self.rows.setContentsMargins(0, 0, 0, 0)
        self.rows.setSpacing(int(SP['0_5'] * scale))
        self.scroll.setWidget(host)
        lay.addWidget(self.scroll, 1)
        self.foot = QFrame()                     # buttons that stay in view (What's new)
        self.foot.setObjectName("SheetFoot")
        self.foot_rows = QVBoxLayout(self.foot)
        self.foot_rows.setContentsMargins(0, int(SP['3'] * scale), 0, 0)
        self.foot_rows.setSpacing(int(SP['0_5'] * scale))
        self.foot.hide()
        lay.addWidget(self.foot)

    def open(self, game: dict, actions: list[GameAction], theatre: bool = False):
        self.game = game
        self._remember_focus()
        self._reset()
        self.title.setText(game.get('display_name', ''))
        self.sub.setText(SOURCE_LABEL.get(game.get('source', 'nexus'), ''))
        last, last_sub, first = None, '', None
        px = int(18 * self.scale)
        for a in actions:
            if a.sub and a.sub != last_sub:
                self.rows.addSpacing(int(SP['2'] * self.scale))
                self.rows.addWidget(label(a.sub.upper(), "SheetSection"))
            elif last is not None and a.section != last and not (a.sub and last_sub):
                self.rows.addSpacing(int(SP['2'] * self.scale))
            last, last_sub = a.section, a.sub
            text = a.label
            if a.desk and theatre:
                text += "  ·  leaves Theatre"
            b = QPushButton(amp(text))
            b.setObjectName("SheetRow")
            b.setProperty('danger', a.danger)
            glyph, role = action_glyph(a), \
                'danger' if a.danger else 'accent' if a.checked else 'subtext'
            look = collection_look(a.key[4:]) if a.key.startswith('col:') else None
            if look:                     # ticked in its colour; else its own icon
                glyph, role = (glyph, look[1] if look[1] != 'subtext' else 'accent') \
                    if a.checked else (look[0], 'subtext')
            set_glyph_icon(b, glyph, px, role, hover_role=None)
            b.setMinimumHeight(int(44 * self.scale))
            b.setEnabled(a.enabled)
            b.clicked.connect(lambda _=False, k=a.key: self._run(k))
            self.rows.addWidget(b)
            if first is None and a.enabled:
                first = b
        self.rows.addStretch()
        self._cover()
        if first is not None:
            first.setFocus(Qt.FocusReason.TabFocusReason)

    def choose(self, title: str, items: list, sub: str = '', text: str = '', focus: int = 0,
               keep_open: bool = False):
        """The sheet as a plain list of choices — anything that isn't a game
        action (a deal's links, a game's collections). `items` are
        (text, glyph, fn) or (text, glyph, fn, checked or a colour role); fn runs once the
        sheet has closed. A widget among them is placed as it is (a
        collection's colour and icon picker). A plain string among them is a
        section header (SORT BY). A role of 'danger' paints a row red.
        `text`, plain, explains above them (a failed install's cause).
        `focus`: which row (of the rows that are choices) starts focused.
        `keep_open`: a pick runs its fn and leaves the sheet up; fn calls
        choose() again with the new ticks (Theatre's Sort & filter)."""
        self._remember_focus()
        self.game = {}
        self._reset()
        self.title.setText(title)
        self.sub.setText(sub)
        if text:
            self.rows.addWidget(plain_label(text, "Muted", wrap=True))
            self.rows.addSpacing(int(SP['3'] * self.scale))
        px = int(18 * self.scale)
        first, rows = None, []
        for item in items:
            if isinstance(item, QWidget):
                self.rows.addWidget(item)
                continue
            if isinstance(item, str):
                if self.rows.count():
                    self.rows.addSpacing(int(SP['2'] * self.scale))
                self.rows.addWidget(label(item.upper(), "SheetSection"))
                continue
            text, glyph, fn, *rest = item
            b = SheetRow(text)
            role = rest[0] if rest and isinstance(rest[0], str) else \
                'accent' if rest and rest[0] else 'subtext'
            b.setProperty('danger', role == 'danger')
            set_glyph_icon(b, glyph, px, role, hover_role=None)
            b.setMinimumHeight(int(44 * self.scale))
            if keep_open:
                b.clicked.connect(lambda _=False, fn=fn: fn())
            else:
                b.clicked.connect(lambda _=False, fn=fn: (self.close_sheet(), fn()))
            self.rows.addWidget(b)
            rows.append(b)
        if rows:
            first = rows[max(0, min(focus, len(rows) - 1))]
        self.rows.addStretch()
        self._cover()
        if first is not None:
            first.setFocus(Qt.FocusReason.TabFocusReason)

    def notes(self, title: str, entries: list[dict], items: list, empty: str = ''):
        """The sheet as release notes (What's new): cards from
        updates.whats_new() grouped New / Improved / Fixed, untyped ones last,
        and `items` ((text, glyph, fn)) pinned below them so the first, which
        has the focus, never scrolls away. `empty` stands in for no entries."""
        self._remember_focus()
        self.game = {}
        self._reset()
        self.title.setText(title)
        self.sub.hide()
        sc = lambda v: int(v * self.scale)       # noqa: E731
        if not entries and empty:
            self.rows.addWidget(plain_label(empty, "Muted", wrap=True))
        for kind in (*NOTE_KINDS, None):
            group = [e for e in entries if e.get('kind') == kind]
            if not group:
                continue
            if kind:
                if self.rows.count():
                    self.rows.addSpacing(sc(SP['3']))
                self.rows.addWidget(label(NOTE_KINDS[kind].upper(), "SheetSection"))
                self.rows.addSpacing(sc(SP['1']))
            for e in group:
                self.rows.addWidget(self._note_card(e))
                self.rows.addSpacing(sc(SP['1']))
        self.rows.addStretch()
        first = None
        for text, glyph, fn in items:
            b = QPushButton(amp(text))
            b.setObjectName("SheetRow")
            set_glyph_icon(b, glyph, sc(18), 'subtext' if first else 'accent', hover_role=None)
            b.setMinimumHeight(sc(44))
            b.clicked.connect(lambda _=False, fn=fn: (self.close_sheet(), fn()))
            self.foot_rows.addWidget(b)
            first = first or b
        self.foot.setVisible(first is not None)
        self._cover()
        if first is not None:
            first.setFocus(Qt.FocusReason.TabFocusReason)

    def _note_card(self, n: dict) -> QFrame:
        """One What's new card: an accent icon tile, a title and its line. A
        plain line (no title, no icon) is just the text."""
        sc = lambda v: int(v * self.scale)       # noqa: E731
        card = QFrame()
        card.setObjectName("NoteCard")
        lay = QHBoxLayout(card)
        lay.setContentsMargins(sc(SP['3']), sc(SP['3']), sc(SP['3']), sc(SP['3']))
        lay.setSpacing(sc(SP['3']))
        if not n.get('title') and not n.get('icon'):
            lay.addWidget(plain_label(n['text'], "NoteLine", wrap=True), 1)
            return card
        tile = QFrame()
        tile.setObjectName("NoteIcon")
        tile.setFixedSize(sc(32), sc(32))
        tl = QHBoxLayout(tile)
        tl.setContentsMargins(0, 0, 0, 0)
        ic = icon_label(G.get(n.get('icon') or '', G['check']), sc(16), P['accent'])
        ic.setAlignment(Qt.AlignmentFlag.AlignCenter)
        tl.addWidget(ic)
        lay.addWidget(tile, 0, Qt.AlignmentFlag.AlignTop)
        col = QVBoxLayout()
        col.setSpacing(sc(SP['0_5']))
        if n.get('title'):
            col.addWidget(plain_label(n['title'], "NoteTitle", wrap=True))
            col.addWidget(plain_label(n['text'], "NoteText", wrap=True))
        else:
            col.addWidget(plain_label(n['text'], "NoteLine", wrap=True))
        lay.addLayout(col, 1)
        return card

    def _reset(self):
        """Empty the sheet for the next use: rows, pinned buttons, subtitle."""
        clear_layout(self.rows)
        clear_layout(self.foot_rows)
        self.foot.hide()
        self.sub.show()

    def default_focus(self):
        return next((w for w in self.findChildren(QPushButton)
                     if w.isEnabled() and not w.isHidden()), None)

    def _run(self, key):
        game = self.game
        self.close_sheet(restore=key not in ('artwork', 'settings', 'view-log', 'uninstall'))
        self.chosen.emit(key, game)

    def close_sheet(self, restore: bool = True):
        if self.isHidden():
            return
        self._uncover()
        self._restore_focus(restore)
        self.closed.emit()

    def keyPressEvent(self, ev):
        if ev.key() in (Qt.Key.Key_Escape, Qt.Key.Key_Menu, Qt.Key.Key_Back):
            self.close_sheet()
        elif ev.key() in (Qt.Key.Key_PageUp, Qt.Key.Key_PageDown):
            bar = self.scroll.verticalScrollBar()      # cards take no focus: page them
            step = bar.pageStep() if ev.key() == Qt.Key.Key_PageDown else -bar.pageStep()
            bar.setValue(bar.value() + step)
        else:
            super().keyPressEvent(ev)

    def mousePressEvent(self, ev):
        if not self.panel.geometry().contains(ev.position().toPoint()):
            self.close_sheet()
        super().mousePressEvent(ev)


class TrailerOverlay(QFrame):
    """A Steam trailer playing over the window (an overlay, not a dialog:
    niri floats dialogs). Esc / B / the close button end it. QtMultimedia
    is imported on first use; the FFmpeg backend plays Steam's HLS streams."""
    closed = pyqtSignal()

    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.setObjectName("SheetScrim")
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.player = None
        lay = QVBoxLayout(self)
        lay.setContentsMargins(SP['6'], SP['5'], SP['6'], SP['6'])
        lay.setSpacing(SP['2'])
        top = QHBoxLayout()
        self.title = label("", "SheetTitle")
        top.addWidget(self.title, 1)
        self.btn_close = icon_button(G['close'], "Close (Esc)", 36)
        self.btn_close.clicked.connect(self.stop)
        top.addWidget(self.btn_close)
        lay.addLayout(top)
        self.host = QVBoxLayout()
        lay.addLayout(self.host, 1)
        self.status = label("", "Muted")
        lay.addWidget(self.status)
        parent.installEventFilter(self)
        self.hide()

    def _ensure(self) -> bool:
        if self.player is not None:
            return True
        try:
            from PyQt6.QtMultimedia import QAudioOutput, QMediaPlayer
            from PyQt6.QtMultimediaWidgets import QVideoWidget
        except ImportError:
            return False
        self.video = QVideoWidget()
        self.host.addWidget(self.video, 1)
        self.audio = QAudioOutput(self)
        self.audio.setVolume(0.6)
        self.player = QMediaPlayer(self)
        self.player.setAudioOutput(self.audio)
        self.player.setVideoOutput(self.video)
        self.player.errorOccurred.connect(self._error)
        self.player.mediaStatusChanged.connect(self._media_status)
        return True

    def play(self, trailer: dict, game_name: str = ''):
        url = str(trailer.get('url') or '')
        if not url.startswith('https://'):
            return
        self.setGeometry(self.parentWidget().rect())
        self.title.setText(" · ".join(x for x in (game_name, trailer.get('name')) if x))
        self.show()
        self.raise_()
        self.setFocus()
        if not self._ensure():
            self.status.setText("Video playback needs Qt Multimedia (qt6-multimedia-ffmpeg).")
            return
        self.status.setText("Loading…")
        self.player.setSource(QUrl(url))
        self.player.play()

    def _media_status(self, st):
        from PyQt6.QtMultimedia import QMediaPlayer
        if st in (QMediaPlayer.MediaStatus.BufferedMedia, QMediaPlayer.MediaStatus.LoadedMedia):
            self.status.setText("")
        elif st == QMediaPlayer.MediaStatus.EndOfMedia:
            self.stop()

    def _error(self, _err, text=''):
        self.status.setText(f"Couldn't play the trailer: {text or 'unknown error'}")

    def stop(self):
        if self.player is not None:
            self.player.stop()
            self.player.setSource(QUrl())
        if self.isVisible():
            with crossfade(self.parentWidget(), MS['exit']):
                self.hide()
            self.closed.emit()

    def keyPressEvent(self, ev):
        if ev.key() in (Qt.Key.Key_Escape, Qt.Key.Key_Back, Qt.Key.Key_Backspace):
            self.stop()
        elif ev.key() == Qt.Key.Key_Space and self.player is not None:
            from PyQt6.QtMultimedia import QMediaPlayer
            (self.player.pause if self.player.playbackState()
             == QMediaPlayer.PlaybackState.PlayingState else self.player.play)()
        else:
            super().keyPressEvent(ev)

    def eventFilter(self, obj, ev):
        if ev.type() == QEvent.Type.Resize and obj is self.parentWidget() and self.isVisible():
            self.setGeometry(obj.rect())
        return False

    def paintEvent(self, ev):
        pt = QPainter(self)
        pt.fillRect(self.rect(), QColor(0, 0, 0, 225))
        pt.end()


def about_html(store: dict | None, reviews: dict | None, hltb: dict | None,
               skip: tuple = ()) -> str:
    """Rich text for the details panel's About section; everything escaped,
    links only to the sites they came from. `skip` drops what the game
    page's context block already shows: 'facts' (genres, release, studio)
    and 'hltb' (the play length)."""
    st, rv, out = store or {}, reviews or {}, []
    if st.get('blurb'):
        out.append(f"<p>{html.escape(st['blurb'])}</p>")
    facts = [x for x in (', '.join(st.get('genres') or []), st.get('release'),
                         ', '.join(st.get('developers') or [])) if x]
    if facts and 'facts' not in skip:
        out.append(f"<p style='color:{P['subtext']}'>{html.escape(' · '.join(facts))}</p>")
    scores = []
    if rv.get('desc'):
        good = (rv.get('percent') or 0) >= 70
        scores.append(f"<span style='color:{P['success'] if good else P['warning']}'>"
                      f"{html.escape(rv['desc'])}</span>"
                      + (f" ({rv['percent']}% of {rv['total']:,})" if rv.get('percent')
                         is not None else ''))
    mc = st.get('metacritic') or {}
    if mc.get('score'):
        scores.append(f"Metacritic {int(mc['score'])}")
    if scores:
        out.append("<p><b>Reviews</b>: " + " · ".join(scores) + "</p>")
    if hltb and hltb.get('main') and 'hltb' not in skip:
        parts = [f"main {hltb['main']:g} h"]
        if hltb.get('plus'):
            parts.append(f"+extras {hltb['plus']:g} h")
        if hltb.get('complete'):
            parts.append(f"100% {hltb['complete']:g} h")
        link = (f" <a href='{html.escape(hltb['url'])}' style='color:{P['accent']}'>HLTB</a>"
                if str(hltb.get('url', '')).startswith('https://howlongtobeat.com/') else '')
        if hltb.get('source') == 'igdb':          # Game-db's fallback when HLTB has no hours
            n = hltb.get('count')
            link = (f" <span style='color:{P['subtext']}'>IGDB"
                    + (f", {int(n)} submission{'s' if n != 1 else ''}" if n else '')
                    + "</span>")
        out.append("<p><b>How long to beat</b>: " + " · ".join(parts) + link + "</p>")
    if str(st.get('url', '')).startswith('https://store.steampowered.com/'):
        out.append(f"<p><a href='{html.escape(st['url'])}' style='color:{P['accent']}'>"
                   "Steam store page</a></p>")
    return "".join(out)


# Siblings, imported last: they import this module too, and every use
# below is inside a function, so the cycle resolves at call time.
from .gameinfo import is_installed, play_enabled, play_label, SOURCE_LABEL  # noqa: E402
from .widgets import (amp, clear_layout, glyph_pixmap, icon_button, icon_label,  # noqa: E402
    label, plain_label, set_glyph_icon)
