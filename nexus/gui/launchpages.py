"""Sub-pages of Manage › Launch (w-184 deep-dives, w-185 Add variable or
wrapper): opened from a tile's "›" or "+ Add", shown in place of the tiles
("‹ Launch / <page>"), with the game page's Apply bar still underneath.

A page reads the panel's current (edited) profile and hands its edit back as
one spec (`panel.set_spec('deep:<tile>', spec)`, the same shape as a tile
edit), so its changes wait for Apply like a switch does. Two things act at
once instead, after asking: a whole launch line (--set-launch, also a
protongen:v1 code), and adds to the base profile (--base-edit, which saves
like Settings does). Nexus never edits MangoHud.conf, OptiScaler.ini or game
files: everything here is environment and wrappers."""

import os
import shlex
import shutil

from PyQt6.QtCore import pyqtSignal, Qt, QUrl
from PyQt6.QtGui import QDesktopServices, QGuiApplication
from PyQt6.QtWidgets import (QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton,
    QVBoxLayout, QWidget)

from nexus import launchedit as le, launchtiles

from .theme import SP

RES = ((1280, 720), (1920, 1080), (2560, 1440), (3440, 1440), (3840, 2160))
REFRESH = (60, 75, 90, 120, 144, 165, 240)
FPS = (30, 40, 45, 60, 72, 90, 120, 144, 165, 240)
FLOWS = (1.0, 0.85, 0.75, 0.5, 0.25)
_POS_GRID = (('top-left', 0, 0), ('top-center', 0, 1), ('top-right', 0, 2),
             ('middle-left', 1, 0), ('middle-right', 1, 2),
             ('bottom-left', 2, 0), ('bottom-center', 2, 1), ('bottom-right', 2, 2))


def format_line(prof: dict | None) -> str:
    """The Steam-style line for a profile (as the CLI's format_launch_options)."""
    prof = prof or {}
    if not (prof.get('env') or prof.get('wrappers') or prof.get('args')):
        return ''
    parts = [f"{k}={shlex.quote(str(v))}" for k, v in prof.get('env') or []]
    parts += [shlex.quote(str(t)) for t in prof.get('wrappers') or []]
    parts.append('%command%')
    parts += [shlex.quote(str(t)) for t in prof.get('args') or []]
    return ' '.join(parts)


def _env(prof: dict) -> dict:
    return {str(k): str(v) for k, v in (prof or {}).get('env') or []}


def screen_mode() -> dict:
    """This PC's display mode, from the primary screen: {w, h, r} in device
    pixels, or {} offscreen."""
    scr = QGuiApplication.primaryScreen()
    if scr is None or QGuiApplication.platformName() == 'offscreen':
        return {}
    size, dpr = scr.size(), scr.devicePixelRatio()
    return {'w': int(round(size.width() * dpr)), 'h': int(round(size.height() * dpr)),
            'r': int(round(scr.refreshRate())) or None}


class Page(QWidget):
    """A sub-page: "‹ Launch / Title" (and the tile's switch), a body of
    label | control rows, and what it writes. `default_focus` is its first
    field; B (Escape) goes back through LaunchPanel.back."""
    tile_key = ''
    title = ''

    def __init__(self, panel):
        super().__init__()
        self.panel = panel
        self.base = getattr(panel, 'scope', 'game') == 'base'    # Settings' base page
        self._loading = False
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(SP['2_5'])
        head = QHBoxLayout()
        head.setSpacing(SP['2'])
        self.btn_back = QPushButton("‹ Base profile" if self.base else "‹ Launch")
        self.btn_back.setObjectName("LaunchLink")
        self.btn_back.clicked.connect(panel.pop)
        head.addWidget(self.btn_back)
        slash = QLabel("/")
        slash.setObjectName("LaunchHint")
        head.addWidget(slash)
        t = QLabel(self.title)
        t.setObjectName("PageTitle")
        head.addWidget(t)
        head.addStretch(1)
        self.switch = None
        if self.tile_key:
            self.switch = Switch(self.title)
            self.switch.toggled.connect(self._switched)
            head.addWidget(self.switch)
        lay.addLayout(head)
        self.body = QVBoxLayout()
        self.body.setSpacing(SP['2'])
        lay.addLayout(self.body)
        self.writes_head = None
        self.writes = None

    # ---- building blocks ----
    def row(self, name: str, widget: QWidget, hint: str = '') -> QHBoxLayout:
        r = QHBoxLayout()
        r.setSpacing(SP['2'])
        lab = QLabel(name)
        lab.setObjectName("LaunchState")
        lab.setFixedWidth(140)
        r.addWidget(lab, 0, Qt.AlignmentFlag.AlignTop if hint == 'top' else
                    Qt.AlignmentFlag.AlignVCenter)
        r.addWidget(widget, 1 if isinstance(widget, QLineEdit) else 0)
        if isinstance(widget, QLineEdit):
            pass
        elif hint and hint != 'top':
            h = QLabel(hint)
            h.setObjectName("LaunchHint")
            h.setWordWrap(True)
            r.addWidget(h, 1)
        else:
            r.addStretch(1)
        self.body.addLayout(r)
        return r

    def note(self, text: str) -> QLabel:
        lab = QLabel(text)
        lab.setObjectName("LaunchHint")
        lab.setWordWrap(True)
        self.body.addWidget(lab)
        return lab

    def section(self, text: str):
        self.body.addWidget(_kicker(text))

    def seg(self, items, changed=None) -> 'SegmentedControl':
        s = SegmentedControl('pill', 30)
        for key, text in items:
            s.add(key, text)
        if changed is not None:
            s.changed.connect(changed)
        return s

    def combo(self, items, changed=None) -> 'NoWheelCombo':
        c = NoWheelCombo()
        for text, data in items:
            c.addItem(text, data)
        if changed is not None:
            c.currentIndexChanged.connect(changed)
        return c

    def add_writes(self, where: str = ''):
        where = where or ("the base launch line" if self.base else "this game's launch line")
        head = QHBoxLayout()
        head.addWidget(_kicker("Writes"))
        head.addStretch(1)
        w = QLabel(where)
        w.setObjectName("LaunchHint")
        head.addWidget(w)
        self.body.addLayout(head)
        self.writes = QLabel()
        self.writes.setObjectName("WritesBox")
        self.writes.setWordWrap(True)
        self.writes.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.body.addWidget(self.writes)

    @staticmethod
    def pick(combo: 'NoWheelCombo', value):
        i = combo.findData(value)
        if i < 0 and value is not None:
            combo.addItem(str(value), value)
            i = combo.count() - 1
        combo.setCurrentIndex(max(0, i))

    # ---- state ----
    def info(self) -> dict:
        return self.panel.view()

    def prof(self) -> dict:
        return self.panel.current_profile()

    def tile(self) -> dict:
        return self.panel.current_tile(self.tile_key) or {}

    def default_focus(self) -> QWidget:
        return self.switch if self.switch is not None else self.btn_back

    def fill(self):
        """Read the current profile into the fields (no edit sent)."""
        self._loading = True
        try:
            if self.switch is not None:
                self.switch.setChecked(bool(self.tile().get('on')))
            self._fill()
        finally:
            self._loading = False
        self.show_writes()

    def _fill(self):
        pass

    def show_writes(self):
        if self.writes is not None:
            self.writes.setText(soft_wrap(format_line(self.prof())) or "(no options)")

    def edited(self, *_):
        """A field changed: send this page's spec."""
        if self._loading:
            return
        spec = self.spec()
        if spec is not None:
            self.panel.set_spec(f"deep:{self.tile_key}", spec)
        if self.switch is not None:              # the page's edit may turn the tile on
            self._loading = True
            self.switch.setChecked(bool(self.tile().get('on')))
            self._loading = False
        self.show_writes()

    def spec(self) -> dict | None:
        return None

    def _switched(self, on: bool):
        if self._loading:
            return
        self.panel.set_tile(self.tile_key, on)
        self.fill()


# ---- Gamescope -------------------------------------------------------------------

class GamescopePage(Page):
    tile_key, title = 'gamescope', "Gamescope"

    def __init__(self, panel):
        super().__init__(panel)
        self.note("Valve's micro-compositor: a fixed size and refresh, FSR upscaling, HDR. "
                  "Helps games that pick the wrong mode.")
        disp = (self.info().get('display') or {})
        self.disp = disp
        res = list(RES)
        if disp.get('w') and (disp['w'], disp['h']) not in res:
            res.insert(0, (disp['w'], disp['h']))
        size_items = [(f"{w}×{h}" + (" · this display" if (w, h) == (disp.get('w'), disp.get('h'))
                                     else ''), (w, h)) for w, h in res]
        self.cb_size = self.combo(size_items, self.edited)
        self.row("Size", self.cb_size)
        hz = list(REFRESH)
        if disp.get('r') and disp['r'] not in hz:
            hz.append(disp['r'])
            hz.sort()
        self.cb_hz = self.combo([(f"{r} Hz", r) for r in hz], self.edited)
        self.row("Refresh", self.cb_hz)
        self.ck_fsr = Switch("FSR upscaling")
        self.ck_fsr.toggled.connect(self.edited)
        self.row("FSR upscaling", self.ck_fsr, "gamescope's own FSR 1, from a smaller size")
        self.cb_render = self.combo([(f"{w}×{h}", (w, h)) for w, h in RES], self.edited)
        self.row("Render at", self.cb_render)
        self.ck_full = Switch("Fullscreen")
        self.ck_full.toggled.connect(self.edited)
        self.row("Fullscreen", self.ck_full)
        self.ck_hdr = Switch("HDR")
        self.ck_hdr.toggled.connect(self.edited)
        self.hdr_row = self.row("HDR", self.ck_hdr, "--hdr-enabled (needs an HDR desktop)")
        self.niri = bool((self.info().get('this_pc') or {}).get('niri'))
        for i in range(self.hdr_row.count()):       # niri can't show HDR: hidden, never greyed
            w = self.hdr_row.itemAt(i).widget()
            if w is not None:
                w.setVisible(not self.niri)
        self.add_writes()
        self.fill()

    def _fill(self):
        g = perf_of(self.prof()).get('gamescope') or {}
        d = self.disp
        self.pick(self.cb_size, (g['w'], g['h']) if g.get('w') and g.get('h') else
                  ((d['w'], d['h']) if d.get('w') else (1920, 1080)))
        self.pick(self.cb_hz, g.get('r') or d.get('r') or 60)
        self.ck_fsr.setChecked(bool(g.get('fsr')))
        if g.get('render_w') and g.get('render_h'):
            self.pick(self.cb_render, (g['render_w'], g['render_h']))
        self.ck_full.setChecked(bool(g.get('fullscreen')))
        self.ck_hdr.setChecked(bool(g.get('hdr')) and not self.niri)
        self.cb_render.setEnabled(self.ck_fsr.isChecked())

    def fields(self) -> dict:
        w, h = self.cb_size.currentData()
        g = {'w': w, 'h': h, 'r': self.cb_hz.currentData(), 'fsr': self.ck_fsr.isChecked(),
             'fullscreen': self.ck_full.isChecked(),
             'hdr': self.ck_hdr.isChecked() and not self.niri}
        if g['fsr']:
            g['render_w'], g['render_h'] = self.cb_render.currentData()
        return g

    def spec(self):
        self.cb_render.setEnabled(self.ck_fsr.isChecked())
        return {'perf': {'gamescope': f"gamescope={gs_spec(self.fields())}"}}


# ---- Frame cap -----------------------------------------------------------------------

class FramecapPage(Page):
    tile_key, title = 'framecap', "Frame cap"

    def __init__(self, panel):
        super().__init__(panel)
        self.note("One number, one limiter.")
        r = (self.info().get('display') or {}).get('r')
        fps = sorted(set(FPS) | ({r} if r else set()))
        self.cb_fps = self.combo([("No cap", 0)] + [(f"{n} fps" + (" · this display" if n == r
                                                                    else ''), n) for n in fps],
                                 self.edited)
        self.row("Cap at", self.cb_fps)
        self.seg_lim = self.seg((('game', "The game layer"), ('mangohud', "MangoHud")),
                                self.edited)
        self.row("Limit with", self.seg_lim)
        self.note("The game layer is DXVK / VKD3D (Direct3D games). MangoHud's limiter also "
                  "covers native Vulkan and OpenGL games, and turns MangoHud on.")
        self.add_writes()
        self.fill()

    def _fill(self):
        lim = le.frame_limit(_env(self.prof()))
        self.pick(self.cb_fps, lim['fps'])
        self.seg_lim.set_current(lim['limiter'] or 'game', animate=False)

    def spec(self):
        fps = int(self.cb_fps.currentData() or 0)
        lim = self.seg_lim.current() or 'game'
        put, drop = le.frame_limit_env(_env(self.prof()), fps, lim)
        spec = {'env': put, 'unset': drop, 'perf': {}}
        if fps and lim == 'mangohud':
            spec['perf']['mangohud'] = 'mangohud=on'
        return spec


# ---- Frame generation (lsfg-vk) --------------------------------------------------------

class FramegenPage(Page):
    tile_key, title = 'framegen', "Frame generation"

    def __init__(self, panel):
        super().__init__(panel)
        self.note("Lossless Scaling frame generation through lsfg-vk, carried by the launch "
                  "line (LSFGVK_ENV=1), so conf.toml isn't changed.")
        self.seg_mult = self.seg((('2', "2×"), ('3', "3×"), ('4', "4×")), self.edited)
        self.row("Multiplier", self.seg_mult)
        self.cb_flow = self.combo([(f"{f:g}" + (" · most accurate" if f == 1.0 else ''), f)
                                   for f in FLOWS], self.edited)
        self.row("Flow scale", self.cb_flow, "Lower is faster, less accurate")
        self.ck_perf = Switch("Performance mode")
        self.ck_perf.toggled.connect(self.edited)
        self.row("Performance mode", self.ck_perf, "The lighter model: cheaper on the GPU")
        self.note("Aim for 50–60 fps real before multiplying. Don't also turn on OptiScaler's "
                  "frame generation.")
        self.add_writes()
        self.fill()

    def _fill(self):
        f = le.lsfg_fields(_env(self.prof()), self.info().get('lsfg'))
        self.seg_mult.set_current(str(f['multiplier']), animate=False)
        self.pick(self.cb_flow, f['flow'])
        self.ck_perf.setChecked(f['performance'])

    def spec(self):
        return framegen_spec(self.info(), {
            'multiplier': int(self.seg_mult.current() or 2), 'flow': self.cb_flow.currentData(),
            'performance': self.ck_perf.isChecked()})


# ---- Power mode ------------------------------------------------------------------------

class PowerPage(Page):
    tile_key, title = 'power', "Power mode"

    def __init__(self, panel):
        super().__init__(panel)
        tools = (self.info().get('this_pc') or {}).get('tools') or {}
        self.seg_mode = self.seg((('game-performance', "game-performance"),
                                  ('gamemoderun', "GameMode"), ('off', "Off")), self.edited)
        for m in ('game-performance', 'gamemoderun'):
            if not tools.get(m):
                self.seg_mode.set_item_visible(m, False)       # not installed: not offered
        self.row("Use", self.seg_mode)
        self.note("game-performance: CachyOS's power profile and gaming scheduler. GameMode: "
                  "Feral's CPU governor and scheduling. One at a time.")
        self.add_writes()
        self.fill()

    def _fill(self):
        segs = launchtiles._segments(self.prof().get('wrappers'))
        names = [s[0].rsplit('/', 1)[-1] for s in segs]
        self.seg_mode.set_current(next((m for m in launchtiles.POWER_MODES if m in names), 'off'),
                                  animate=False)

    def spec(self):
        return {'perf': {'mode': f"mode={self.seg_mode.current() or 'off'}"}}


# ---- Upscaling (FSR 4, XeSS, OptiScaler) -----------------------------------------------

class UpscalingPage(Page):
    tile_key, title = 'upscaling', "Upscaling"

    def __init__(self, panel):
        super().__init__(panel)
        info = self.info()
        pc = info.get('this_pc') or {}
        self.seg_how = self.seg((('fsr4', "FSR 4 upgrade"), ('xess', "XeSS upgrade"),
                                 ('optiscaler', "OptiScaler")), self.edited)
        if not pc.get('fsr4'):
            self.seg_how.set_item_visible('fsr4', False)
        if self.base:                        # per game: it depends on the game's folder
            self.seg_how.set_item_visible('optiscaler', False)
        self.row("How", self.seg_how)
        self.how_note = self.note("")
        facts = info.get('game_facts') or {}
        chips = QHBoxLayout()
        chips.setSpacing(SP['1_5'])
        bits = [info.get('proton') or '']
        ups = [u.upper() if len(u) <= 4 else u for u in facts.get('upscalers') or []]
        if ups:
            bits.append(f"Game: {', '.join(ups)}")
        for b in bits:
            if b:
                lab = QLabel(b)
                lab.setObjectName("TileBadge")
                lab.setProperty('kind', 'base')
                chips.addWidget(lab)
        chips.addStretch(1)
        only = QLabel("This game only")
        only.setObjectName("TileBadge")
        chips.addWidget(only)
        if self.base:                        # not shown yet: a parentless show is a window
            only.setVisible(False)
        self.body.addLayout(chips)
        # A copy of OptiScaler already in the game folder: two copies crash.
        self.copy_path = (facts.get('dlls') or {}).get('optiscaler')
        self.warn = QFrame()
        self.warn.setObjectName("Banner")
        wl = QVBoxLayout(self.warn)
        wl.setContentsMargins(SP['3'], SP['2'], SP['3'], SP['2'])
        name = (self.copy_path or '').replace('\\', '/').rsplit('/', 1)[-1]
        t = QLabel(f"This game folder already has an OptiScaler copy ({name}). Two copies "
                   "crash at start.")
        t.setWordWrap(True)
        wl.addWidget(t)
        wr = QHBoxLayout()
        n = QLabel("Nexus never deletes game files.")
        n.setObjectName("LaunchHint")
        wr.addWidget(n, 1)
        self.btn_folder = QPushButton("Show the folder")
        self.btn_folder.clicked.connect(self._show_folder)
        wr.addWidget(self.btn_folder)
        self.btn_use_copy = QPushButton("Use the folder copy")
        self.btn_use_copy.setToolTip("Turns Proton's OptiScaler off for this game")
        self.btn_use_copy.clicked.connect(self._use_copy)
        wr.addWidget(self.btn_use_copy)
        wl.addLayout(wr)
        self.body.addWidget(self.warn)
        self.opti = QWidget()
        ol = QVBoxLayout(self.opti)
        ol.setContentsMargins(0, 0, 0, 0)
        ol.setSpacing(SP['2'])
        keep, self.body = self.body, ol
        self.section("Upscaler")
        self.seg_asks = self.seg(le.OPTI_ASKS, self.edited)
        self.row("Game asks for", self.seg_asks)
        self.note("Pick that one in the game's menu. With DLSS on AMD or Intel, Nexus shows the "
                  "game an NVIDIA card so the option appears.")
        self.seg_use = self.seg(le.OPTI_USES, self.edited)
        self.row("Upscaler to use", self.seg_use, "Best on RDNA 4" if pc.get('rdna4') else '')
        self.section("Frame generation")
        self.seg_fg = self.seg(le.OPTI_FG, self.edited)
        self.row("OptiScaler FG", self.seg_fg)
        self.fg_note = self.note("The Frame generation tile (lsfg-vk) does the same job. Turn "
                                 "on one, not both.")
        self.section("In game")
        self.cb_key = self.combo([(t, k) for k, t in le.OPTI_KEYS], self.edited)
        self.row("Menu key", self.cb_key, "Opens OptiScaler's own overlay")
        self.section("If it doesn't load")
        self.cb_name = self.combo([(n, n) for n in le.OPTI_NAMES], self.edited)
        self.row("Load as", self.cb_name, "Try d3d12.dll or dbghelp.dll")
        self.ed_extra = QLineEdit()
        self.ed_extra.setObjectName("LaunchLine")
        self.ed_extra.setPlaceholderText("Section.key=value;…")
        self.ed_extra.editingFinished.connect(self.edited)
        self.row("OptiScaler.ini lines", self.ed_extra)
        self.body = keep
        self.body.addWidget(self.opti)
        self.add_writes()
        self.note("proton-cachyos writes OptiScaler.ini next to the game at launch. Nexus never "
                  "edits the file itself.")
        self.fill()

    def _fill(self):
        env = _env(self.prof())
        how = ('optiscaler' if env.get('PROTON_USE_OPTISCALER') == '1' else
               'xess' if env.get('PROTON_XESS_UPGRADE') == '1' else 'fsr4')
        if how == 'fsr4' and self.seg_how.item('fsr4').isHidden():
            how = 'xess' if self.base else 'optiscaler'
        if how == 'optiscaler' and self.base:
            how = 'fsr4' if not self.seg_how.item('fsr4').isHidden() else 'xess'
        self.seg_how.set_current(how, animate=False)
        f = le.optiscaler_fields(env)
        self.seg_asks.set_current(f['asks'], animate=False)
        self.seg_use.set_current(f['use'], animate=False)
        self.seg_fg.set_current(f['fg'], animate=False)
        self.pick(self.cb_key, f['key'])
        self.pick(self.cb_name, f['name'])
        self.ed_extra.setText(f['extra'])
        self._sync()

    def _sync(self):
        how = self.seg_how.current()
        self.opti.setVisible(how == 'optiscaler')
        self.warn.setVisible(bool(self.copy_path) and how == 'optiscaler')
        self.how_note.setText({
            'fsr4': "Proton swaps the game's FSR 3.1 for FSR 4 (RDNA 3 and 4).",
            'xess': "Proton swaps the game's XeSS for the newest XeSS.",
            'optiscaler': "OptiScaler sits between the game and its upscaler: the game asks "
                          "for DLSS, FSR or XeSS, and OptiScaler hands the frame to the one "
                          "you pick."}.get(how, ''))

    def spec(self):
        self._sync()
        env = _env(self.prof())
        how = self.seg_how.current() or 'fsr4'
        opti_keys = ('PROTON_USE_OPTISCALER', 'PROTON_OPTISCALER_NAME',
                     'PROTON_OPTISCALER_CONFIG')
        if how == 'fsr4':
            return {'perf': {'upscaler': 'upscaler=fsr4'},
                    'unset': [k for k in ('PROTON_XESS_UPGRADE', *opti_keys) if k in env]}
        if how == 'xess':
            return {'perf': {'upscaler': 'upscaler=off'}, 'env': {'PROTON_XESS_UPGRADE': '1'},
                    'unset': [k for k in opti_keys if k in env]}
        put = le.optiscaler_env({'asks': self.seg_asks.current(), 'use': self.seg_use.current(),
                                 'key': self.cb_key.currentData() or '',
                                 'fg': self.seg_fg.current() or 'auto',
                                 'name': self.cb_name.currentData(),
                                 'extra': self.ed_extra.text().strip()})
        drop = [k for k in ('PROTON_FSR4_UPGRADE', 'PROTON_XESS_UPGRADE', *opti_keys)
                if k in env and k not in put]
        return {'env': put, 'unset': drop}

    def _show_folder(self):
        if self.copy_path:
            QDesktopServices.openUrl(QUrl.fromLocalFile(
                self.copy_path.replace('\\', '/').rsplit('/', 1)[0]))

    def _use_copy(self):
        env = _env(self.prof())
        self.panel.set_spec('deep:upscaling', {'unset': [
            k for k in ('PROTON_USE_OPTISCALER', 'PROTON_OPTISCALER_NAME',
                        'PROTON_OPTISCALER_CONFIG', 'PROTON_FSR4_UPGRADE') if k in env]})
        self.fill()


# ---- MangoHud ---------------------------------------------------------------------------

class MangoHudPage(Page):
    tile_key, title = 'mangohud', "MangoHud"

    def __init__(self, panel):
        super().__init__(panel)
        self.note("Frame rate and system stats over the game.")
        info = self.info()
        base = info.get('base') or {}
        self.follows = base.get('state') == 'follow'
        self.seg_from = self.seg((('base', "Base profile"), ('game', "This game")),
                                 self._from_picked)
        r = self.row("Settings from", self.seg_from)
        self.btn_reset = QPushButton("Reset to base")
        self.btn_reset.setObjectName("LaunchLink")
        self.btn_reset.clicked.connect(self._reset)
        r.addWidget(self.btn_reset)
        for i in range(r.count()):
            w = r.itemAt(i).widget()
            if w is not None:
                w.setVisible(self.follows)
        self.section("Look")
        self.field_resets: dict[str, QPushButton] = {}
        self.seg_preset = self.seg([(k, t) for k, t, _n in le.MANGO_PRESETS], self.edited)
        self._field_reset('preset', self.row("Preset", self.seg_preset), top=False)
        grid_host = QFrame()
        grid_host.setObjectName("PosGrid")
        g = QGridLayout(grid_host)
        g.setContentsMargins(SP['2'], SP['2'], SP['2'], SP['2'])
        g.setSpacing(SP['2'])
        self.pos_btns: dict[str, QPushButton] = {}
        for pos, row_, col in _POS_GRID:
            b = QPushButton()
            b.setObjectName("PosDot")
            b.setCheckable(True)
            b.setToolTip(pos.replace('-', ' ').capitalize())
            b.setAccessibleName(pos.replace('-', ' '))
            b.clicked.connect(lambda _=False, p=pos: self._pos_picked(p))
            g.addWidget(b, row_, col)
            self.pos_btns[pos] = b
        self.pos_text = QLabel()
        self.pos_text.setObjectName("LaunchState")
        pr = self.row("Position", grid_host, 'top')
        pr.insertWidget(2, self.pos_text, 0, Qt.AlignmentFlag.AlignTop)
        self.pos_reset = self._field_reset('position', pr)
        chips = QWidget()
        fl = FlowLayout(chips, margin=0, spacing=SP['1_5'])
        self.stat_chips: dict[str, QPushButton] = {}
        for key, text in le.MANGO_STATS:
            c = QPushButton(text)
            c.setObjectName("Chip")
            c.setCheckable(True)
            c.toggled.connect(self.edited)
            fl.addWidget(c)
            self.stat_chips[key] = c
        chips.setMinimumWidth(300)
        self._field_reset('stats', self.row("Show", chips, 'top'))
        self.section("Frame limit")
        self.lim_text = QLabel()
        self.lim_text.setObjectName("LaunchState")
        lr = self.row("Limit", self.lim_text)
        change = QPushButton("Change")
        change.setObjectName("LaunchLink")
        change.clicked.connect(self._to_framecap)
        lr.addWidget(change)
        self.section("Keys and logs")
        self.cb_key = self.combo([(k.replace('_R', ' Right').replace('_L', ' Left')
                                   .replace('Shift', 'Shift').replace('+', ' + '), k)
                                  for k in le.MANGO_KEYS], self.edited)
        self._field_reset('toggle_hud', self.row("Show / hide", self.cb_key), top=False)
        self.ck_log = Switch("Log every run")
        self.ck_log.toggled.connect(self.edited)
        self._field_reset('log', self.row("Log every run", self.ck_log,
                                          "Benchmark keeps its own log either way"), top=False)
        self.ck_cfg = Switch("My MangoHud.conf")
        self.ck_cfg.toggled.connect(self.edited)
        self._field_reset('read_cfg', self.row("My MangoHud.conf", self.ck_cfg,
                                               "Read it too, then apply these on top"),
                          top=False)
        self.add_writes()
        self.note("Your MangoHud.conf is read, never edited. Benchmark adds its log options to "
                  "the same variable.")
        self.fill()

    def _fill(self):
        env = _env(self.prof())
        f = le.mangohud_fields(env.get('MANGOHUD_CONFIG'))
        if 'MANGOHUD_CONFIG' not in env:
            f['read_cfg'] = True
        self._extra = f['extra']
        self.seg_preset.set_current(f['preset'], animate=False)
        self._pos = f['position'] or 'top-left'
        self._show_pos()
        for k, c in self.stat_chips.items():
            c.setChecked(k in f['stats'])
            c.setEnabled(f['preset'] == 'custom')
        self.pick(self.cb_key, f['toggle_hud'] or le.MANGO_KEYS[0])
        self.ck_log.setChecked(f['log'])
        self.ck_cfg.setChecked(f['read_cfg'])
        self._fps_limit = f['fps_limit']
        lim = le.frame_limit(env)
        self.lim_text.setText("No cap" if not lim['fps'] else
                              f"{lim['fps']} fps, from the Frame cap tile"
                              + (" (MangoHud limits it)" if lim['limiter'] == 'mangohud' else ''))
        base_changes = (self.info().get('base') or {}).get('changes') or []
        own = 'MANGOHUD_CONFIG' in base_changes or 'MANGOHUD_CONFIG' in \
            {k for s in self.panel.specs.values() for k in (s.get('env') or {})}
        self.seg_from.set_current('game' if own else 'base', animate=False)
        self.btn_reset.setVisible(self.follows and own)
        mine = self._mine()
        for field, b in self.field_resets.items():
            b.setVisible(self.follows and bool(le.mango_reset_keys(field, mine,
                                                                   self.panel.reset_keys)))

    def _mine(self) -> list[str]:
        """The MANGOHUD_CONFIG items this game overrides (its stored fields)."""
        return ((self.info().get('base') or {}).get('fields') or {}).get('MANGOHUD_CONFIG') or []

    _FIELD_NAMES = {'preset': "preset", 'position': "position", 'stats': "stats",
                    'toggle_hud': "show / hide key", 'log': "log setting",
                    'read_cfg': "MangoHud.conf setting"}

    def _field_reset(self, field: str, row: QHBoxLayout, top: bool = True) -> QPushButton:
        """A field's own Reset to base, at the end of its row (added to the
        row before _fill hides it: a parentless hide/show is a window)."""
        b = QPushButton("Reset to base")
        b.setObjectName("LaunchLink")
        b.setToolTip(f"This game's {self._FIELD_NAMES[field]} goes; the base profile's comes "
                     "back. Unapplied MangoHud edits here go too.")
        b.clicked.connect(lambda _=False, f=field: self._reset_field(f))
        row.addWidget(b, 0, Qt.AlignmentFlag.AlignTop if top else Qt.AlignmentFlag.AlignVCenter)
        self.field_resets[field] = b
        return b

    def _show_pos(self):
        for p, b in self.pos_btns.items():
            b.setChecked(p == self._pos)
        self.pos_text.setText(self._pos.replace('-', ' ').capitalize())

    def _pos_picked(self, pos: str):
        self._pos = pos
        self._show_pos()
        self.edited()

    def _from_picked(self, key: str):
        if not self._loading and key == 'base':
            self._reset()

    def _drop_pending(self):
        """Pending MANGOHUD_CONFIG writers go: this page's and Frame cap's."""
        self.panel.set_spec('deep:mangohud', None)
        if 'MANGOHUD_CONFIG' in (self.panel.specs.get('deep:framecap') or {}).get('env', {}):
            self.panel.set_spec('deep:framecap', None)

    def _reset(self):
        self._drop_pending()
        self.panel.reset_key('MANGOHUD_CONFIG')
        self.fill()

    def _reset_field(self, field: str):
        """One field back to the base's: --reset-to-base for each of its
        items the game overrides (the page's pending edit goes, as for the
        whole page)."""
        keys = le.mango_reset_keys(field, self._mine(), self.panel.reset_keys)
        self._drop_pending()
        for k in keys:
            self.panel.reset_key(k)
        self.fill()

    def _to_framecap(self):
        self.panel.open_deep('framecap')

    def fields(self) -> dict:
        preset = self.seg_preset.current() or 'custom'
        for c in self.stat_chips.values():
            c.setEnabled(preset == 'custom')
        return {'read_cfg': self.ck_cfg.isChecked(), 'preset': preset, 'position': self._pos,
                'stats': [k for k, c in self.stat_chips.items() if c.isChecked()],
                'toggle_hud': self.cb_key.currentData(), 'log': self.ck_log.isChecked(),
                'fps_limit': self._fps_limit, 'extra': self._extra}

    def spec(self):
        value = le.mangohud_value(self.fields())
        self.panel.unreset_key('MANGOHUD_CONFIG')
        self.seg_from.set_current('game', animate=False)
        self.btn_reset.setVisible(self.follows)
        return {'env': {'MANGOHUD_CONFIG': value} if value else {},
                'unset': [] if value else ['MANGOHUD_CONFIG'],
                'perf': {'mangohud': 'mangohud=on'}}


# ---- Add to the launch (w-185) -------------------------------------------------------------

class AddPage(Page):
    """Add a variable or a wrapper (This game: waits for Apply; Base profile:
    saved at once), or use a whole launch line."""
    title = "Add to the launch"
    MAX_ROWS = 25

    def __init__(self, panel, tab: str = 'variable'):
        super().__init__(panel)
        info = self.info()
        self.pc = info.get('this_pc') or {}
        top = QHBoxLayout()
        top.setSpacing(SP['2'])
        self.seg_tab = self.seg((('variable', "Variable"), ('wrapper', "Wrapper"),
                                 ('line', "Launch line")), self._tab)
        top.addWidget(self.seg_tab)
        top.addStretch(1)
        self.body.addLayout(top)
        self.seg_scope = self.seg((('game', "This game"), ('base', "Base profile")),
                                  self._scope_picked)
        self.scope_row = QWidget()
        keep, self.body = self.body, QVBoxLayout(self.scope_row)
        self.body.setContentsMargins(0, 0, 0, 0)
        self.row("Add to", self.seg_scope, "Base reaches every game that follows it")
        self.body = keep
        self.body.addWidget(self.scope_row)
        self.seg_scope.set_current('base' if self.base else 'game', animate=False)
        self.tabs: dict[str, QWidget] = {}
        self.tabs['variable'] = self._variable_tab()
        self.tabs['wrapper'] = self._wrapper_tab()
        self.tabs['line'] = self._line_tab()
        for w in self.tabs.values():
            self.body.addWidget(w)
        self.seg_tab.set_current(tab, animate=False)
        self._tab(tab)

    def default_focus(self):
        return self.seg_tab.item(self.seg_tab.current() or 'variable')

    def _tab(self, key: str):
        for k, w in self.tabs.items():
            w.setVisible(k == key)
        self.scope_row.setVisible(key != 'line' and not self.base)
        if key == 'wrapper':
            self._fill_wrappers()
        elif key == 'variable':
            self._search()

    def _scope(self) -> str:
        return self.seg_scope.current() or 'game'

    def _scope_picked(self, _key: str):
        self._search()
        self._check_typed(self.ed_type.text())

    def _reach_text(self) -> str:
        n = int(((self.info().get('base') or {}).get('counts') or {}).get('follow') or 0)
        return f"{n} game{'s' * (n != 1)}" if n else "every game that follows it"

    def _add_env(self, key: str, value: str):
        if self._scope() == 'base':
            args = ['--base-edit', '--try-env', f"{key}={value}"]
            if le.check_entry(f"{key}={value}")['kind'] == 'risky':
                self._pending_base = args
                ask(self, f"Add {key} to the base profile?",
                    f"{key} loads another program into the game's launcher, and the base "
                    f"profile reaches {self._reach_text()}. Add it only if you trust it.",
                    "Add anyway", self._send_base, danger=True)
                return
            self.panel.run_now.emit(args, f"Adding {key} to the base profile")
            self._added(key)
            return
        self.panel.set_spec(f"add:{key}", {'env': {key: value}})
        self._added(key)

    def _send_base(self):
        args = self._pending_base
        self.panel.run_now.emit(args, f"Adding {args[2].partition('=')[0]} to the base profile")

    def _add_wrapper(self, argv: list[str], name: str):
        where = self.cb_place.currentData()          # Place it (None: Nexus order)
        if self._scope() == 'base':
            args = ['--base-edit', '--try-wrapper', shlex.join(argv)]
            if where:
                args += ['--try-place', f"{name}={where}"]
            self.panel.run_now.emit(args, f"Adding {name} to the base profile")
            self._added(name)
            return
        spec = {'wrap': {name: argv}}
        if where:
            spec['place'] = {name: where}
        self.panel.set_spec(f"wrap:{name}", spec)
        self._added(name)

    def _added(self, what: str):
        self.cb_place.setCurrentIndex(0)             # the next add starts at Nexus order
        self.status.setText(f"Added {what} to the base profile." if self.base else
                            f"Added {what}: it waits for Apply below.")
        if self.seg_tab.current() == 'wrapper':
            self._fill_wrappers()

    # ---- variables ----
    def _variable_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(SP['2'])
        self.ed_search = QLineEdit()
        self.ed_search.setPlaceholderText("Search: stutter, HDR, controller…")
        self.ed_search.textChanged.connect(self._search)
        lay.addWidget(self.ed_search)
        chips = QWidget()
        fl = FlowLayout(chips, margin=0, spacing=SP['1_5'])
        self.cat_chips: dict[str, QPushButton] = {}
        for cid, title in [('', "All")] + [c for c in launchtiles.CATEGORIES if c[0] != 'debug']:
            c = QPushButton(amp(title))
            c.setObjectName("Chip")
            c.setCheckable(True)
            c.setChecked(cid == '')
            c.clicked.connect(lambda _=False, k=cid: self._cat_picked(k))
            fl.addWidget(c)
            self.cat_chips[cid] = c
        lay.addWidget(chips)
        self._cat = ''
        self.results = QVBoxLayout()
        self.results.setSpacing(SP['1'])
        lay.addLayout(self.results)
        foot = QHBoxLayout()
        f = QLabel("Variables this PC can't use aren't listed. Logs and debug switches:")
        f.setObjectName("LaunchHint")
        f.setWordWrap(True)
        foot.addWidget(f, 1)
        dbg = QPushButton("Debug in protongen")
        dbg.setObjectName("LaunchLink")
        dbg.clicked.connect(self.panel.protongen_wanted)
        foot.addWidget(dbg)
        lay.addLayout(foot)
        lay.addWidget(_kicker("Or type it"))
        trow = QHBoxLayout()
        self.ed_type = QLineEdit()
        self.ed_type.setObjectName("LaunchLine")
        self.ed_type.setPlaceholderText("NAME=value")
        self.ed_type.textChanged.connect(self._check_typed)
        self.ed_type.returnPressed.connect(self._add_typed)
        trow.addWidget(self.ed_type, 1)
        self.btn_typed = QPushButton("Add")
        self.btn_typed.clicked.connect(self._add_typed)
        trow.addWidget(self.btn_typed)
        lay.addLayout(trow)
        self.typed_check = QLabel()
        self.typed_check.setObjectName("CheckLine")
        self.typed_check.setWordWrap(True)
        lay.addWidget(self.typed_check)
        self.status = QLabel()
        self.status.setObjectName("LaunchHint")
        lay.addWidget(self.status)
        self._check_typed('')
        return w

    def _cat_picked(self, cid: str):
        self._cat = cid
        for k, c in self.cat_chips.items():
            c.setChecked(k == cid)
        self._search()

    def _known(self) -> dict:
        labels = {t[0]: t[2] for t in launchtiles.TILES}
        return {e['key']: {'label': e['label'], 'tile': e['tile'],
                           'tile_label': labels.get(e['tile'])}
                for e in launchtiles.catalog(None)}

    def _search(self, *_):
        clear_layout(self.results)
        hits = launchtiles.catalog(self.pc, self._cat or None, self.ed_search.text())
        if self._scope() == 'base':                       # OptiScaler is per game, always
            hits = [e for e in hits if e['key'] not in le.OPTI_ENV_KEYS]
        titles = dict(launchtiles.CATEGORIES)
        for e in hits[:self.MAX_ROWS]:
            self.results.addWidget(self._result_row(e, titles))
        if not hits:
            none = QLabel("Nothing in the catalog matches. Type it below.")
            none.setObjectName("LaunchHint")
            self.results.addWidget(none)
        elif len(hits) > self.MAX_ROWS:
            more = QLabel(f"{len(hits) - self.MAX_ROWS} more: narrow the search.")
            more.setObjectName("LaunchHint")
            self.results.addWidget(more)

    def _result_row(self, e: dict, titles: dict) -> QWidget:
        row = QFrame()
        row.setObjectName("AddRow")
        rl = QVBoxLayout(row)
        rl.setContentsMargins(SP['3'], SP['2'], SP['2'], SP['2'])
        rl.setSpacing(SP['1'])
        top = QHBoxLayout()
        name = ElideLabel(e['label'], "TileName")
        name.setToolTip(e['label'])
        top.addWidget(name, 1)
        for r in e['risks']:
            tag = QLabel({'anti-cheat': "Anti-cheat risk", 'runs code': "Runs code"}.get(r, r))
            tag.setObjectName("TileBadge")
            tag.setProperty('kind', 'warning')
            top.addWidget(tag)
        cat = QLabel(titles.get(e['category'], ''))
        cat.setObjectName("TileBadge")
        cat.setProperty('kind', 'base')
        top.addWidget(cat)
        value = None
        if len(e['values']) > 1:
            value = NoWheelCombo()
            for v in e['values']:
                value.addItem(v, v)
            if e['default'] in e['values']:
                value.setCurrentIndex(e['values'].index(e['default']))
            top.addWidget(value)
        add = QPushButton("Add")
        add.clicked.connect(lambda _=False, k=e['key'], d=e['default'], c=value: self._add_env(
            k, c.currentData() if c is not None else (d if d is not None else '1')))
        top.addWidget(add)
        rl.addLayout(top)
        key = ElideLabel(f"{e['key']}={e['default'] if e['default'] is not None else '1'}",
                         "RawLine")
        rl.addWidget(key)
        if e['help']:
            h = QLabel(e['help'])
            h.setObjectName("LaunchHint")
            h.setWordWrap(True)
            rl.addWidget(h)
        return row

    def _check_typed(self, text: str):
        got = le.check_entry(text, self._known()) if text.strip() else None
        if got and self._scope() == 'base' and got['key'] in le.OPTI_ENV_KEYS:
            got = {**got, 'kind': 'refused',
                   'reason': "OptiScaler is set per game: add it on this game's Upscaling page."}
        self._typed = got
        if got is None:
            self.typed_check.setText('')
            self.btn_typed.setEnabled(False)
            self.btn_typed.setText("Add")
            return
        mark = {'refused': "✕", 'risky': "⚠", 'known': "✓", 'ok': "✓"}[got['kind']]
        self.typed_check.setText(f"{mark}  {got['reason']}")
        self.typed_check.setProperty('kind', got['kind'])
        self.typed_check.style().unpolish(self.typed_check)
        self.typed_check.style().polish(self.typed_check)
        self.btn_typed.setEnabled(got['kind'] != 'refused')
        self.btn_typed.setText("Add anyway" if got['kind'] == 'risky' else "Add")

    def _add_typed(self):
        got = self._typed
        if not got or got['kind'] == 'refused':
            return
        self._add_env(got['key'], got['value'])
        self.ed_type.clear()

    # ---- wrappers ----
    def _wrapper_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(SP['2'])
        n = QLabel("Wrappers run before the game, outermost first. A new one takes Nexus's "
                   "order unless you place it; the ones already there keep theirs.")
        n.setObjectName("LaunchHint")
        n.setWordWrap(True)
        lay.addWidget(n)
        prow = QHBoxLayout()
        prow.setSpacing(SP['2'])
        plab = QLabel("Place it")
        plab.setObjectName("LaunchState")
        prow.addWidget(plab)
        self.cb_place = NoWheelCombo()
        self.cb_place.setToolTip("Where the next wrapper you add goes among this launch's "
                                 "wrappers")
        prow.addWidget(self.cb_place)
        prow.addStretch(1)
        lay.addLayout(prow)
        self.wrap_rows = QVBoxLayout()
        self.wrap_rows.setSpacing(SP['1'])
        lay.addLayout(self.wrap_rows)
        lay.addWidget(_kicker("Other program"))
        orow = QHBoxLayout()
        self.ed_prog = QLineEdit()
        self.ed_prog.setObjectName("LaunchLine")
        self.ed_prog.setPlaceholderText("nice -n 5")
        self.ed_prog.textChanged.connect(self._check_prog)
        orow.addWidget(self.ed_prog, 1)
        self.btn_prog = QPushButton("Add anyway")
        self.btn_prog.clicked.connect(self._add_prog)
        orow.addWidget(self.btn_prog)
        lay.addLayout(orow)
        self.prog_check = QLabel()
        self.prog_check.setObjectName("CheckLine")
        self.prog_check.setWordWrap(True)
        lay.addWidget(self.prog_check)
        lay.addWidget(_kicker("Runs as"))
        self.runs_as = QLabel()
        self.runs_as.setObjectName("WritesBox")
        self.runs_as.setWordWrap(True)
        lay.addWidget(self.runs_as)
        self._check_prog('')
        return w

    def _wrapper_names(self) -> list[str]:
        names = set(le.WRAPPER_RANK)
        for wd in launchtiles.load_params()['wrapper']:
            k = str(wd.get('requires') or wd.get('key') or '')
            if k and not launchtiles.irrelevance(self.pc, wd.get('gpu'), wd.get('needs')):
                names.add(k)
            elif k in names and launchtiles.irrelevance(self.pc, wd.get('gpu'), wd.get('needs')):
                names.discard(k)
        return sorted(names, key=lambda n: (le.WRAPPER_RANK.get(n, le.DEFAULT_WRAPPER_RANK), n))

    def _fill_place(self, prof: dict):
        """Place it: Nexus order, outermost, after each wrapper the launch
        has now, innermost. The choice stays while it still exists."""
        keep = self.cb_place.currentData()
        names = [os.path.basename(sg[0]) for sg in launchtiles._segments(prof.get('wrappers'))]
        self.cb_place.blockSignals(True)
        self.cb_place.clear()
        self.cb_place.addItem("Nexus order", None)
        self.cb_place.addItem("Outermost", 'first')
        for n in names:
            self.cb_place.addItem(f"After {n}", f"after:{n}")
        self.cb_place.addItem("Innermost", 'last')
        i = self.cb_place.findData(keep)
        self.cb_place.setCurrentIndex(max(0, i))
        self.cb_place.blockSignals(False)

    def _fill_wrappers(self):
        clear_layout(self.wrap_rows)
        prof = self.prof()
        self._fill_place(prof)
        pkgs = self.pc.get('pkg') or {}
        for i, name in enumerate(self._wrapper_names(), 1):
            got = le.check_wrapper(name, self.pc, prof, shutil.which)
            row = QFrame()
            row.setObjectName("AddRow")
            rl = QHBoxLayout(row)
            rl.setContentsMargins(SP['3'], SP['1'], SP['2'], SP['1'])
            rl.setSpacing(SP['2'])
            num = QLabel(str(i))
            num.setObjectName("LaunchHint")
            num.setFixedWidth(16)
            rl.addWidget(num)
            lab = QLabel(name)
            lab.setObjectName("WrapName")
            lab.setMinimumWidth(150)
            rl.addWidget(lab)
            state = {'own_tile': "On its own tile", 'in_use': "In use", 'known': "Installed",
                     'missing': "Not installed", 'other': "Installed"}[got['kind']]
            st = QLabel(state)
            st.setObjectName("LaunchHint")
            rl.addWidget(st)
            rl.addStretch(1)
            if got['kind'] == 'known' and got['reason'] != "Installed.":
                why = QLabel(got['reason'])
                why.setObjectName("CheckLine")
                why.setProperty('kind', 'risky')
                rl.addWidget(why)
            if got['kind'] == 'own_tile':
                label = next(t[2] for t in launchtiles.TILES if t[0] == name)
                b = QPushButton(f"{label} tile")
                b.setObjectName("LaunchLink")
                b.clicked.connect(lambda _=False, k=name: self.panel.open_deep(k))
                rl.addWidget(b)
            elif got['kind'] == 'known':
                b = QPushButton("Add")
                b.clicked.connect(lambda _=False, a=got['argv'], n=name: self._add_wrapper(a, n))
                rl.addWidget(b)
            elif got['kind'] == 'missing' and pkgs.get(name):
                b = QPushButton("Copy install command")
                b.setObjectName("LaunchLink")
                b.clicked.connect(lambda _=False, p=pkgs[name]: QGuiApplication.clipboard()
                                  .setText(f"sudo pacman -S {p}"))
                rl.addWidget(b)
            self.wrap_rows.addWidget(row)
        self.runs_as.setText(soft_wrap(format_line(prof)) or "(no options)")

    def _check_prog(self, text: str):
        got = le.check_wrapper(text, self.pc, self.prof(), shutil.which) if text.strip() else None
        self._prog = got
        if got is None:
            self.prog_check.setText('')
            self.btn_prog.setEnabled(False)
            return
        ok = got['kind'] in ('other', 'known')
        mark = "⚠" if got['kind'] == 'other' else "✓" if ok else "✕"
        self.prog_check.setText(f"{mark}  {got['reason']}")
        self.prog_check.setProperty('kind', 'risky' if got['kind'] == 'other' else
                                    'ok' if ok else 'refused')
        self.prog_check.style().unpolish(self.prog_check)
        self.prog_check.style().polish(self.prog_check)
        self.btn_prog.setEnabled(ok)
        self.btn_prog.setText("Add anyway" if got['kind'] == 'other' else "Add")

    def _add_prog(self):
        got = self._prog
        if got and got['kind'] in ('other', 'known'):
            self._add_wrapper(got['argv'], got['name'])
            self.ed_prog.clear()

    # ---- a whole launch line ----
    def _line_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(SP['2'])
        n = QLabel("Paste a whole launch line (ENV=value wrapper %command% arguments) or a "
                   "protongen:v1 code. It replaces "
                   + ("the base profile, for every game that follows it." if self.base else
                      "this game's options when you use it."))
        n.setObjectName("LaunchHint")
        n.setWordWrap(True)
        lay.addWidget(n)
        self.ed_line = QLineEdit()
        self.ed_line.setObjectName("LaunchLine")
        self.ed_line.setPlaceholderText("PROTON_ENABLE_WAYLAND=1 mangohud %command% -dx12")
        self.ed_line.setText(self.info().get('launch_options') or '')
        self.ed_line.returnPressed.connect(self._use_line)
        lay.addWidget(self.ed_line)
        br = QHBoxLayout()
        self.btn_line = QPushButton("Use this line")
        self.btn_line.setObjectName("Primary")
        self.btn_line.clicked.connect(self._use_line)
        br.addWidget(self.btn_line)
        self.btn_clear = QPushButton("Clear the options")
        self.btn_clear.setToolTip("No variables, wrappers or arguments: Steam and Heroic get "
                                  "an empty line too")
        self.btn_clear.clicked.connect(self._clear_line)
        br.addWidget(self.btn_clear)
        br.addStretch(1)
        pg = self.info().get('protongen') or {}
        self.btn_pull = QPushButton("Pull from protongen")
        self.btn_pull.setToolTip(pg.get('launch_options') or '')
        self.btn_pull.clicked.connect(self._pull)
        self.btn_pull.setVisible(bool(pg.get('differs')))
        br.addWidget(self.btn_pull)
        lay.addLayout(br)
        args_box = QWidget()                 # per game: not on the base
        al = QVBoxLayout(args_box)
        al.setContentsMargins(0, 0, 0, 0)
        al.setSpacing(SP['2'])
        lay.addWidget(args_box)
        args_box.setVisible(not self.base)
        lay = al
        lay.addWidget(_kicker("Game arguments"))
        ar = QHBoxLayout()
        self.ed_args = QLineEdit()
        self.ed_args.setObjectName("LaunchLine")
        self.ed_args.setPlaceholderText("-dx12 -skipintro")
        self.ed_args.setText(shlex.join((self.info().get('profile') or {}).get('args') or []))
        self.ed_args.returnPressed.connect(self._use_args)
        ar.addWidget(self.ed_args, 1)
        self.btn_args = QPushButton("Set arguments")
        self.btn_args.clicked.connect(self._use_args)
        ar.addWidget(self.btn_args)
        lay.addLayout(ar)
        a = QLabel("What comes after %command%: passed to the game itself.")
        a.setObjectName("LaunchHint")
        lay.addWidget(a)
        return w

    def _use_line(self):
        text = self.ed_line.text().strip()
        if not text:
            self._clear_line()
            return
        preview = protongen_code_preview(text)
        ask(self, "Use this launch line?",
            preview if preview is not None else
            (f"The base profile becomes:\n{text}\n\nEvery game that follows it gets it at its "
             "next launch." if self.base else
             f"This game's options become:\n{text}\n\nPending changes on this page are "
             "dropped."),
            "Use it", self._send_line, danger=False)

    def _send_line(self):
        self.panel.run_line(self.ed_line.text().strip())

    def _clear_line(self):
        ask(self, "Clear the base profile?" if self.base else "Clear the launch options?",
            "No variables, wrappers or arguments in the base: games that follow it start "
            "plain, apart from their own changes." if self.base else
            "No variables, wrappers or arguments for this "
            "game; Steam and Heroic get an empty line too. Its Proton stays.", "Clear",
            self._send_clear, danger=True)

    def _send_clear(self):
        self.panel.run_line('')

    def _use_args(self):
        """The current line (pending edits included) with these arguments,
        through --set-launch like a pasted line, after asking."""
        prof = self.prof()
        try:
            args = shlex.split(self.ed_args.text())
        except ValueError:
            args = self.ed_args.text().split()
        self._args_line = format_line({**prof, 'args': args}) or '%command%'
        ask(self, "Set the game's arguments?",
            f"This game's options become:\n{self._args_line}\n\nChanges waiting for Apply go "
            "into this line; the Apply bar's own copies are dropped.",
            "Set them", self._send_args, danger=False)

    def _send_args(self):
        self.panel.run_line(self._args_line)

    def _pull(self):
        self.panel.run_now.emit(['--from-protongen', self.panel.slug], "Pulling protongen tuning")


PAGES = {'gamescope': GamescopePage, 'framecap': FramecapPage, 'framegen': FramegenPage,
         'power': PowerPage, 'optiscaler': UpscalingPage, 'upscaling': UpscalingPage,
         'mangohud': MangoHudPage}


# Siblings, imported last: they import this module too, and every use
# below is inside a function, so the cycle resolves at call time.
from .launchpanel import _kicker, framegen_spec, gs_spec, perf_of  # noqa: E402
from .settings import Switch  # noqa: E402
from .details import ElideLabel  # noqa: E402
from .widgets import (amp, ask, clear_layout, FlowLayout, NoWheelCombo,  # noqa: E402
    protongen_code_preview, SegmentedControl, soft_wrap)
