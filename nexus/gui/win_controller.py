"""Controllers, Theatre (TV) mode and the button hints; requests from a
second `nexus` launch."""

import os
import time

from PyQt6.QtCore import QProcess, Qt, QTimer
from PyQt6.QtWidgets import QApplication, QLineEdit

from nexus import categories, platform, winfocus
from nexus.platform import profile

from .art import anim_ms, art_source, HERO_KINDS
from .common import alive
from .effects import effect_mode, record_place, TEXTURES
from .snow import snow_mode, SnowLayer
from .theme import EVENT, G, GLYPHS, GRAD, LOOK, MS, P
from .widgets import NaveBackdrop, RecordBackdrop

# Settings > Controls "Start Nexus in Theatre: On a TV": a screen this big or
# bigger. EDID sizes outside 10-120" are made up (projectors report 0, some
# TVs an aspect ratio like 16x9 cm), so they count as "not a TV".
TV_INCHES = 32
PAD_LEAVE_MS = 10_000          # last pad gone after a pad brought Theatre: back after this
PAD_OFF_S = 10                 # a pad turned off on purpose goes away within this (s)


def screen_inches(w_mm, h_mm) -> float | None:
    """The diagonal in inches, or None when the size is missing or not
    believable (under 10" or over 120")."""
    if not w_mm or not h_mm or w_mm <= 0 or h_mm <= 0:
        return None
    inches = (w_mm ** 2 + h_mm ** 2) ** 0.5 / 25.4
    return inches if 10 <= inches <= 120 else None


class ControllerMixin:
    """Part of MainWindow (nexus/gui/window.py), which mixes it in; `self` is
    the window."""

    _power_caps = frozenset()       # what the system allows, as last read
    _power_reading = False

    def _maybe_attract(self):
        """Start the screensaver, unless a game runs or something's open."""
        if not self._theatre or self._playing or self._launching \
                or not self.isActiveWindow() or self.trailer_view.isVisible() \
                or self.theatre.trailer.isVisible() or self.theatre_sheet.isVisible() \
                or self.theatre_settings.isVisible() or self.quick.isVisible() \
                or self.theatre_modal.isVisible() or self.attract.running:
            self._on_activity()                         # look again later
            return
        self.attract.start(self._games)

    def _apply_controls(self, controls: dict | None = None):
        """Settings → Controls, applied at once (a library preference)."""
        classic_on = bool(controls and controls.get('ribbon_classic') is True
                          and not self.prefs.controls.get('ribbon_classic'))
        if controls is not None:
            self.prefs.controls = {**self.prefs.controls, **controls}
            if 'close_to_tray' in controls:
                self.prefs.close_to_tray_set = True
            self.prefs.save()
            if 'dedupe' in controls:
                mark_duplicates(self._games, self.prefs.controls['dedupe'])
                self._home_sig = None
                self.apply_filter()
        self.theatre.a_plays = self.prefs.controls['pad_a'] == 'play'
        if not self.prefs.controls['attract']:
            self._idle_timer.stop()
        else:
            self._on_activity()
        self.theatre.double_plays = self.prefs.controls['double_click'] == 'play'
        self.sounds.configure(self.prefs.controls['sounds'], self.prefs.controls['volume'])
        self.theatre.set_layout(self.prefs.controls['theatre_layout'])      # w-108
        self._sync_ribbon()
        if classic_on:
            self.background.ribbon_marks()          # Classic colours just turned on (w-110)
        self.theatre.refresh_ribbon()               # A plays, the Settings items
        self.sync_tray()
        if hasattr(self, 'hints'):
            self._update_hints()

    def _sync_ribbon(self):
        """The background's ribbon: in Theatre with the Ribbon layout only."""
        on = getattr(self, '_theatre', False) and self.theatre.layout_mode == 'ribbon'
        self.background.set_ribbon(self.prefs.controls['ribbon_motion'] if on else 'off',
                                   self.prefs.controls['ribbon_classic'])
        self.background.set_ribbon_awake(on and self._ribbon_awake())
        self._sync_snow()

    def _window_awake(self) -> bool:
        """The app is active and not minimized, and no game runs or starts:
        the common ground for everything that moves on its own."""
        return bool(getattr(self, '_app_active', True) and not self.isMinimized()
                    and not self._playing and not self._launching)

    def _theatre_clear(self) -> bool:
        """Nothing sits over Theatre's content: no screensaver, details,
        search, reader, quick menu or sheet."""
        th = self.theatre
        return bool(not self.attract.running and not th.details.isVisible()
                    and not (th.search.isVisible() or th.reader.isVisible()
                             or self.quick.isVisible() or self._open_sheet() is not None))

    def _ribbon_awake(self) -> bool:
        """Whether 'Moving' may run: the app is active, no game runs or starts,
        the screensaver is off, and the Ribbon itself shows (no page over it)."""
        th = self.theatre
        return bool(self._window_awake() and self._theatre_clear()
                    and th.pages.currentWidget() is th.ribbon)

    def _sync_effects(self):
        """The theme effects' say-so (w-223): the worn event's background
        texture, then the snow. Called on page and Theatre changes, the
        window waking or sleeping, and by _sync_event."""
        self._sync_texture()
        self._sync_snow_layers()
        self._sync_record()

    _sync_snow = _sync_effects                  # the old name: callers and tests use it

    def _sync_texture(self):
        """The event's texture (grain, dots, tint) on the window's background,
        baked into its cached base: on desk Home and in Theatre, plain on
        every other page. Static, so reduced or no motion is the same still
        frame ('still'); Glow Off and High contrast hide it."""
        bg = getattr(self, 'background', None)
        if bg is None or getattr(self, 'dashboard', None) is None:
            return
        kn = EVENT.get('knobs') or {}
        preset = kn.get('background', 'none')
        strength = kn.get('background_strength', 'subtle')
        here = self._theatre or self.current() == self.HOME
        on = preset in TEXTURES and strength in ('subtle', 'full') and here
        self._bg_mode = effect_mode(on, self._window_awake(), motion=anim_ms(1) > 0,
                                    glow=LOOK['glow'], contrast=LOOK['contrast'])
        bg.set_layer((preset, strength) if self._bg_mode != 'none' else None)

    RECORD_TABS_ART = 0.55           # Tabs (C Record): the spotlight art dimmed over the record
    RECORD_FIELD_DARKER = 126        # the sun label: the accent, this much darker (QColor.darker)

    def _sync_record(self):
        """Theatre's pressed record (w-225, theatre_bg = 'record'): the art
        of the game in focus, pressed into grooves in the Look's accent and
        partner, behind Theatre only (the desktop never gets it). The Ribbon
        sets it as a sun on the hint bar; Tabs puts it to the right (C
        Record). It follows focus with a cross-fade of MS['record'] while
        effects may move ('run'); a still frame switches at once; Glow Off
        and High contrast hide it."""
        bg, th = getattr(self, 'background', None), getattr(self, 'theatre', None)
        if bg is None or th is None or not hasattr(self, 'hints'):
            return
        if getattr(self, '_record', None) is None:
            self._record = RecordBackdrop(bg)
            self._record_game = None
            th.focus_game.connect(self._record_focus)
        knob = (EVENT.get('knobs') or {}).get('theatre_bg')
        nave = bool(self._theatre and knob == 'nave')
        if not nave:
            self._sync_nave(False)               # first: the record shares its layer
        on = bool(self._theatre and knob == 'record')
        self._record_mode = effect_mode(on, self._window_awake(), motion=anim_ms(1) > 0,
                                        glow=LOOK['glow'], contrast=LOOK['contrast'])
        if self._record_mode == 'none':
            self._record.clear()
        else:
            self._record_show(self._record_game)
        if nave:
            self._sync_nave(True)
        tabs = self._record_mode != 'none' and th.layout_mode != 'ribbon'
        th.set_art_alpha(self.RECORD_TABS_ART if tabs else 1.0)

    def _sync_nave(self, on: bool):
        """Vespers' nave (w-238, theatre_bg = 'nave'): one still image behind
        Theatre only, the same through reduced or no motion; Glow Off and High
        contrast hide it. It shares the record's layer, never both at once."""
        if getattr(self, '_nave', None) is None:
            self._nave = NaveBackdrop(self.background)
        mode = effect_mode(on, True, motion=False, glow=LOOK['glow'], contrast=LOOK['contrast'])
        if mode == 'none':
            self._nave.clear()
        else:
            self._nave.show((P['text'], P['accent']))

    def record_place(self):
        """Where Theatre's record is drawn now (a QRect), None without one."""
        if not self._theatre or getattr(self, '_record_mode', 'none') == 'none':
            return None
        w, h = self.background.width(), self.background.height()
        mode = 'ribbon' if self.theatre.layout_mode == 'ribbon' else 'tabs'
        return record_place(mode, w, h, h - self.hints.sizeHint().height())

    def _record_focus(self, g):
        """Theatre's focus rested on a game (the tint's signal): its record."""
        if g is None:
            return                               # a tab, a news card: the record stays
        self._record_game = g
        if self._theatre and getattr(self, '_record_mode', 'none') != 'none':
            self._record_show(g)

    def _record_show(self, g):
        from PyQt6.QtGui import QColor
        path = art_source(g, HERO_KINDS)[0] if g else None
        mode = 'ribbon' if self.theatre.layout_mode == 'ribbon' else 'tabs'
        moves = anim_ms(1) > 0 and self._window_awake()          # 'run', asked now
        fade = anim_ms(MS['record'], 'fade') if moves else 0
        field = QColor(P['accent']).darker(self.RECORD_FIELD_DARKER)
        self._record.show(path, mode, (P['accent'], GRAD['dusk'][1]), field,
                          foot=self.hints.sizeHint().height(), fade_ms=fade)

    def _sync_snow_layers(self):
        """Snowfall (w-177): the Stage's layer on desk Home, Theatre's over its
        content. Each host's say-so goes to its layer, which owns the rest."""
        theatre_layer = getattr(self, '_snow_theatre', None)
        dash = getattr(self, 'dashboard', None)
        if theatre_layer is None or dash is None:
            return
        art_w = dash.stage.art
        if not alive(self._snow_stage) or self._snow_stage.parent() is not art_w:
            self._snow_stage = SnowLayer(art_w, fade=0.4, clip=True)
        awake = self._window_awake()
        stage_awake = (awake and not self._theatre and self.current() == self.HOME
                       and art_w.isVisible() and self._open_sheet() is None
                       and self._open_modal() is None)
        clear = self._theatre_clear() and self._open_modal() is None
        theatre_awake = awake and self._theatre and clear
        theatre_over = self._theatre and not clear           # something sits over Theatre
        motion, glow, contrast = anim_ms(1) > 0, LOOK['glow'], LOOK['contrast']
        for layer, host_awake in ((self._snow_stage, stage_awake),
                                  (theatre_layer, theatre_awake)):
            mode = snow_mode(LOOK['snow'], host_awake, motion=motion, glow=glow,
                             contrast=contrast)
            layer.set_mode('none' if layer is theatre_layer and theatre_over else mode)

    def _ribbon_app_state(self, state):
        self._app_active = state == Qt.ApplicationState.ApplicationActive
        self._sync_ribbon()

    def _open_on_play(self, game):
        self._tile_clicked(game, Qt.KeyboardModifier.NoModifier)
        QTimer.singleShot(0, lambda: alive(self.details.btn_play)
                          and self.details.btn_play.isVisible()
                          and self.details.btn_play.isEnabled()
                          and focus_and_reveal(self.details.btn_play))

    def _poll_battery(self):
        """Controller battery for the top bar and the hint bar (sysfs, cheap):
        every minute, and whenever a pad comes or goes."""
        from nexus import gamepad
        self._battery_timer.start(60_000)
        pads = gamepad.battery()
        self.topbar.set_battery(pads)
        b = pads[0] if pads else None
        self.hints.set_battery(f"Controller {b['percent']}%" + (" ⚡" if b['charging'] else '')
                               if b else '')
        low = b and b['percent'] < 15 and not b['charging']
        if low and not getattr(self, '_battery_warned', False):
            self.toast(f"Controller battery low ({b['percent']}%).", 'warning', None, 6000)
        self._battery_warned = bool(low)

    def _pad_connected(self, name, kind, guid='', hotplug=False):
        self._pad_leave_timer.stop()                    # a pad is back: Theatre stays
        self._battery_timer.start(1500)                 # sysfs appears just after
        self.hints.kind = kind
        self.input.set('pad')
        back_on = name in self._pad_off_gone            # turned off on purpose: switching
        self._pad_off_gone.discard(name)                # it on again doesn't bring Theatre
        if hotplug and not back_on and self._pad_may_enter():
            self.set_theatre(True)
            self._theatre_auto = True                   # so it leaves the way it came
            self.toast("Theatre mode. Start opens the menu, F11 leaves.", 'info', None, 4000)
            return
        self._sync_hints()
        self.toast(f"{name} connected — D-pad to move, {GLYPHS.get(kind, GLYPHS['xbox'])['a']} "
                   f"to select.", 'info', None, 4000)
        if QApplication.focusWidget() is None:
            t = self.default_focus()
            t and focus_and_reveal(t)

    def _pad_may_enter(self) -> bool:
        """Settings > Controls "Switch to Theatre when a controller
        connects", and nothing in the way: Nexus in front, no game running
        or starting, no sheet, palette, search or setup open, and no pad
        still connected from when Theatre was left by hand."""
        return bool(self.prefs.controls.get('theatre_on_pad')) and not self._theatre \
            and not self._pad_suppressed and self.isActiveWindow() \
            and not (self._playing or self._launching) and self._open_sheet() is None \
            and self._open_modal() is None and not self.palette.isVisible() and not self.desk_search.isVisible() \
            and self.current() != self.SETUP and QApplication.activeModalWidget() is None

    def _pad_disconnected(self, name):
        self._battery_timer.start(500)
        self._sync_hints()
        off = self._pad_off.pop(name, None)
        if off is not None and time.monotonic() - off < PAD_OFF_S:
            # Turned off on purpose (the quick menu, or a long Guide hold):
            # no toast, Theatre stays and is the user's now (no leave timer),
            # and its next power-on doesn't bring Theatre.
            self._pad_off_gone.add(name)
            self._theatre_auto = False
            self._pad_leave_timer.stop()
            if not self.ctrl.pads.physical:
                self._pad_suppressed = False
            return
        if self.ctrl.pads.physical:
            self.toast(f"{name} disconnected.", 'info', None, 3000)
            return
        self._pad_suppressed = False                    # the pad Theatre was left with is gone
        if self._theatre and self._theatre_auto:
            self._pad_leave_timer.start(PAD_LEAVE_MS)   # a battery swap or a Bluetooth blip
            self.toast(f"{name} disconnected.", 'info', None, 3000)
        elif self._theatre:
            self.toast("Controller disconnected. Reconnect it, or press F11 to leave Theatre.",
                       'info', None, 6000)
        else:
            self.toast(f"{name} disconnected.", 'info', None, 3000)

    def _pad_turned_off(self, name):
        """The pad went away while its Guide button was held: it's being
        turned off, so _pad_disconnected (next) takes it quietly."""
        self._pad_off[name] = time.monotonic()

    def _pad_off_target(self) -> tuple[str, str] | None:
        """What "Turn off controller" turns off: (name, Bluetooth address) of
        the one real pad that's connected, when this platform can disconnect
        it. None (no row) with two pads (sysfs can't say which is which), a
        wired pad, an SDL without GUIDs, or on Windows."""
        ctrl = getattr(self, 'ctrl', None)
        if ctrl is None:
            return None
        from nexus import gamepad
        g = ctrl.pads
        real = [iid for iid in g.pads if iid not in g.virtual]
        if len(real) != 1:
            return None
        ids = gamepad.guid_ids(g.guids.get(real[0], ''))
        if ids is None or ids[0] != gamepad.BUS_BLUETOOTH:
            return None
        addrs = platform.bluetooth_pads([ids[1:]])
        return (g.pads[real[0]][1], addrs[0]) if len(addrs) == 1 else None

    def _turn_pad_off(self):
        """The quick menu's Turn off controller: mark the pad first, so its
        removal is quiet, then ask BlueZ to disconnect it."""
        self.quick.close_menu()
        target = self._pad_off_target()
        if target is not None:
            name, address = target
            self._pad_off[name] = time.monotonic()
            if platform.bluetooth_disconnect(address):
                return
            self._pad_off.pop(name, None)
        self.toast("Couldn't turn the controller off.", 'error')

    def _pad_leave_timeout(self):
        """The last pad didn't come back: Theatre leaves the way it came."""
        if not (self._theatre and self._theatre_auto) or self.ctrl.pads.physical \
                or self._playing or self._launching:
            return
        self.set_theatre(False)
        self.toast("Controller disconnected, back to the desktop.", 'info', None, 5000)

    def _input_changed(self, mode: str):
        """The mouse or keyboard took over: Theatre is now the user's, never
        left on its own."""
        if mode in ('mouse', 'keyboard'):
            self._theatre_auto = False
            self._pad_leave_timer.stop()
        self._sync_hints()

    def _screen_mm(self) -> tuple | None:
        """The window's screen's physical size in mm: the platform's answer
        (Windows reads the EDID), else Qt's."""
        screen = self.screen()
        if screen is None:
            return None
        g = screen.geometry()
        got = platform.screen_size_mm(g.x() + 1, g.y() + 1)
        if got:
            return got
        size = screen.physicalSize()
        return size.width(), size.height()

    def theatre_on_start(self):
        """Settings > Controls "Start Nexus in Theatre" on a normal start:
        Always, or On a TV (a screen of TV_INCHES or more). Never during
        first-run setup; it never leaves Theatre by itself later."""
        rule = self.prefs.controls.get('theatre_start', 'never')
        if self._first_run or rule not in ('always', 'tv'):
            return
        if rule == 'tv':
            inches = screen_inches(*(self._screen_mm() or (None, None)))
            if inches is None or inches < TV_INCHES:
                return
        self.set_theatre(True)

    def _pad_used(self):
        if QApplication.focusWidget() is None or QApplication.focusWidget().window() is not self:
            t = self.default_focus()
            t and focus_and_reveal(t)

    def _nav_order(self):
        """LB / RB cycle the content tabs (the system pages are one press
        of B away, back on Home)."""
        return [p for p in self.TABS if not self.nav[p].isHidden()]

    def _pad_action(self, act):
        if self.intro is not None:                      # any button ends an event's intro
            self.intro.skip()
            return
        modal = self._open_modal()
        if modal is not None:
            # A question is up (w-66): the pad answers it and does nothing
            # else. A on its text field types with a keyboard over it (Steam's
            # when it runs); Y on that keyboard is a space.
            kb = modal.scope()
            if act == 'keyboard' and modal.field is not None \
                    and QApplication.focusWidget() is modal.field:
                if self._steam_up():
                    QProcess.startDetached('steam', ['steam://open/keyboard'])
                else:
                    modal.type_with(self.theatre.search if self._theatre else self.desk_search)
            elif act == 'search' and kb is not modal:
                kb.type(' ')
            elif act == 'search' and self.room.picking():   # Make room (w-192): Y removes
                modal._submit()
            self._update_hints()
            return
        if act in ('start', 'quick'):
            # Start and Guide: Theatre's quick menu, from any screen; on the
            # desktop, into Theatre (F11 is the way straight out).
            if self._theatre:
                self.toggle_quick()
            else:
                self.set_theatre(True)
            return
        if self._theatre and self.quick.isVisible():
            return                                  # LB / RB / View / Y: not under the menu
        if self._theatre and self.theatre_settings.isVisible():
            if act == 'view':
                self.theatre_settings.close_sheet()
            return                                  # nor under Theatre's settings
        if self._theatre and act in ('page-prev', 'page-next') \
                and self.theatre.details.isVisible():
            # The game page: LB / RB switch the drawer's sections.
            if not self.theatre.trailer.isVisible() and self._open_sheet() is None:
                self.theatre.details.cycle_section(-1 if act == 'page-prev' else 1)
                self._update_hints()
            return
        if self._theatre and act == 'view':             # a context button, not a tab switch
            if self._open_sheet() is not None:
                self._open_sheet().close_sheet()            # View closes Sort & filter
            elif not self.theatre.trailer.isVisible():
                self.theatre.view_pressed()
            self._update_hints()
            return
        if self._theatre and act in ('page-prev', 'page-next'):
            if self.theatre.reader.isVisible():
                if self._open_sheet() is None:
                    self.theatre.reader.step(-1 if act == 'page-prev' else 1)
                return
            self.theatre.cycle_tab(-1 if act == 'page-prev' else 1)
            return
        if self._theatre and act == 'search':
            if self.theatre.search.isVisible():
                self.theatre.search.type(' ')        # Y on the keyboard: a space
            elif self.theatre.category_open() and not self.theatre.details.isVisible():
                self.theatre.pick_for_me()           # Pick for me (w-100): pick_in -> surprise
            elif not self.theatre.details.isVisible():
                self.theatre.open_search()
            self._update_hints()
            return
        if act in ('page-prev', 'page-next') and self.current() == self.SETUP:
            return                                  # setup's buttons leave it, not LB / RB
        if act in ('page-prev', 'page-next'):
            order = self._nav_order()
            cur = self.current()
            i = order.index(cur) if cur in order else 0
            self.go(order[(i + (1 if act == 'page-next' else -1)) % len(order)])
            QTimer.singleShot(anim_ms(50), lambda: alive(self) and focus_and_reveal(self.default_focus()))
        elif act == 'view' and self.current() == self.LIBRARY \
                and (self._filter_open() or not self._category_open()):
            self._toggle_filter()                   # w-117: View is the Filter popover
        elif act == 'view' and self.current() == self.LIBRARY:
            page, views = self.catpage, categories.VIEWS    # a category's page: its own views
            page.set_view(views[(views.index(page.view) + 1) % len(views)])
            QTimer.singleShot(anim_ms(50), self._focus_category)
        elif act == 'search':
            if self.desk_search.isVisible():
                self.desk_search.type(' ')           # Y on the keyboard: a space
            elif self._steam_up():
                self._focus_search()
                self._pad_action('keyboard')
            else:
                self.sheet.close_sheet(restore=False)
                self.desk_search.open([g for g in self._games if not g.get('hidden')])
            self._update_hints()
        elif act == 'keyboard':
            # Steam's on-screen keyboard, when Steam is running (Big Picture's).
            if self._steam_up():
                QProcess.startDetached('steam', ['steam://open/keyboard'])

    def _desk_search_picked(self, g):
        self.desk_search.setVisible(False)
        self._reveal_game(g['slug'])
        self._open_on_play(g)
        self._update_hints()

    def _desk_search_closed(self):
        self._update_hints()
        t = self.default_focus()
        if t is not None and self.input.mode != 'mouse':
            focus_and_reveal(t)

    def _toggle_tv(self):
        self.set_theatre(not self._theatre)

    # ---- the quick menu: Theatre's system panel ----
    def toggle_quick(self):
        """Guide, Start, F10 or a remote's Home key in Theatre: open or close
        the quick menu. It replaces an open Options sheet."""
        if not self._theatre:
            return
        if self.attract.running:                        # the press ends the screensaver
            self.attract.stop()
            self._on_activity()
            return
        if self.quick.isVisible():
            self.quick.close_menu()
            return
        if self.theatre_modal.isVisible():
            return                                      # answer the question first
        self.theatre_sheet.close_sheet()
        self.theatre_settings.close_sheet()
        game = now_playing(self._games)
        self._read_power_caps()                         # for the next opening
        # Resume while a game runs or starts, else Exit Theatre; never a
        # row with a section (POWER), whatever joins the menu.
        self.quick.open(self._quick_rows(game), self._quick_pads(),
                        focus='resume' if game else 'exit-theatre', now_playing=game)
        self._update_hints()

    def _read_power_caps(self):
        """Ask the system what it allows (D-Bus on Linux, seconds when it's
        stuck) off the GUI thread: on entering Theatre and at every opening
        of the menu. An open menu keeps its rows, so nothing jumps."""
        if self._power_reading:
            return

        def got(caps, err):
            if not alive(self):
                return
            self._power_reading = False
            if err is None:
                self._power_caps = frozenset(caps)

        self._power_reading = True
        in_thread(platform.power_caps, got)

    def _quick_rows(self, game: dict | None = None) -> list:
        """The menu's rows, top to bottom: Resume (and Quit game) while `game`
        runs or starts (Now playing), Settings (Theatre's sheet), then Exit
        Theatre and Quit Nexus. Rows with a section (POWER: Turn off
        controller, Sleep, Restart PC, Shut down) sit at the bottom of the
        panel."""
        rows = []
        if game is not None:                    # Quit game once it's really running
            rows.append(QuickRow('resume', "Resume", G['play']))
            if game.get('playing'):
                rows.append(QuickRow('quit-game', "Quit game", G['stop'], danger=True))
        rows += [QuickRow('settings', "Settings", G['settings'], gap=bool(rows)),
                 QuickRow('exit-theatre', "Exit Theatre", G['log_out'], gap=True),
                 QuickRow('quit', "Quit Nexus", G['close'])]
        if self._pad_off_target() is not None:          # Bluetooth, Linux
            rows.append(QuickRow('pad-off', "Turn off controller", G['gamepad'], section='POWER'))
        for action, label, glyph in (('sleep', "Sleep", 'moon'), ('restart', "Restart PC", 'restart'),
                                     ('shutdown', "Shut down", 'power')):
            if action in self._power_caps:
                rows.append(QuickRow(f'power-{action}', label, G[glyph], section='POWER',
                                     danger=action != 'sleep'))
        return rows

    def _quick_pads(self) -> list[dict]:
        """The connected pads for the menu's strip (Steam's virtual copy of
        a real one left out). sysfs can't tell which pad a battery is, so a
        battery shows only when there's one pad."""
        ctrl = getattr(self, 'ctrl', None)
        if ctrl is None:
            return []
        from nexus import gamepad
        g = ctrl.pads
        names = [n for iid, (_h, n, _k) in g.pads.items() if not g.shadowed(iid)]
        batt = gamepad.battery() if len(names) == 1 else []
        return [{'name': n, 'percent': batt[0]['percent'] if batt else None,
                 'charging': bool(batt and batt[0]['charging'])} for n in names]

    def _quick_chosen(self, key: str):
        game = self.quick.now_game
        if key == 'resume' and game is not None:
            self.quick.close_menu(restore=False)
            self.resume_game(game)
        elif key == 'quit-game' and game is not None:
            self._ask_quit_game(game, self.quick)
        elif key == 'settings':
            self.quick.close_menu()                     # focus back first: the sheet returns there
            self.open_theatre_settings()
        elif key == 'exit-theatre':
            self.quick.close_menu(restore=False)
            self.set_theatre(False)
        elif key == 'pad-off':
            self._turn_pad_off()
        elif key == 'power-sleep':
            self._power_now('sleep')
        elif key in ('power-restart', 'power-shutdown'):
            self._ask_power(key[6:])
        elif key == 'quit':
            reasons = self._quit_reasons()
            if reasons:                                 # asks only with work to lose
                self.quick.ask("Quit Nexus?", "\n\n".join(reasons), "Quit anyway",
                               G['close'], self.quit_after_jobs)
                self._update_hints()
                return
            self.quick.close_menu(restore=False)
            self._tray_quit = True                      # quit for real, not to the tray
            self.close()

    def open_theatre_settings(self, focus_key: str | None = None):
        """Theatre's settings sheet (the gear, the quick menu's Settings, X
        on a setting in the Ribbon: on that row), with the values as they
        are now."""
        if not self._theatre:
            return
        self.theatre_sheet.close_sheet(restore=False)
        self.theatre_settings.open(self.prefs.controls, self.prefs.appearance,
                                   focus_key or None)
        self._feed_theatre_accounts()           # its ACCOUNTS rows (w-237)
        self._update_hints()

    def _power_now(self, action: str):
        """Save what Nexus keeps, then ask the OS. close() would only go to
        the tray, so the window stays; a refusal toasts and the row stays."""
        self.quick.close_menu(restore=False)
        self.prefs.save()

        def done(ok, _err):
            if not ok and alive(self):
                self.toast("Couldn't " + {'sleep': "sleep", 'restart': "restart",
                                          'shutdown': "shut down"}[action]
                           + " — the system refused.", 'error')

        power = platform.power
        in_thread(lambda: power(action), done)      # it answers once the system took it

    def _ask_power(self, action: str):
        game = self.quick.now_game
        title = "Restart this PC?" if action == 'restart' else "Shut down this PC?"
        text = (f"{game.get('display_name', game['slug'])} is running; anything you haven't "
                f"saved will be lost." if game is not None and game.get('playing')
                else "Anything you haven't saved will be lost.")
        self.quick.ask(title, text, "Restart" if action == 'restart' else "Shut down",
                       G['restart' if action == 'restart' else 'power'],
                       lambda: self._power_now(action))
        self._update_hints()

    def handle_remote(self, argv: list):
        """Another `nexus` launch handed us its arguments (see InstanceServer),
        or the background agent something it found (no raising the window)."""
        if argv[:1] in (['--agent-ready'], ['--agent-install']):
            self._agent_message(argv)
            return
        if '--leave-theatre' in argv:
            self.set_theatre(False)
            return
        if '--hidden' in argv:              # the Startup shortcut, with Nexus already up
            return
        if '--theatre' in argv:
            self.set_theatre(True)
        self.bring_to_front()

    def bring_to_front(self):
        if self.isMinimized() or not self.isVisible():
            self._unminimize()
        self.raise_()
        self.activateWindow()
        # Wayland ignores activateWindow() from a background app; niri can do
        # it — through `niri msg`, on the thread pool (up to 2 s each).
        if winfocus.available():
            pid = os.getpid()

            def focus_own():
                wid = winfocus.own_window(winfocus.windows(), pid=pid)
                return wid is not None and winfocus.focus(wid)
            in_thread(focus_own, lambda *_: None)

    def set_theatre(self, on: bool):
        """Theatre mode: full screen, controller first, for the TV. Any call
        makes it the user's Theatre (only _pad_connected marks one a pad
        brought, after this); leaving it with a pad still connected keeps
        that pad from bringing it straight back."""
        self._theatre_auto = False
        self._pad_leave_timer.stop()
        if on == self._theatre:
            return
        for m in (self.modal, self.theatre_modal):      # a question stays with its shell
            m.cancel(restore=False)
        self._close_foryou()                            # Home's For you now list (w-89)
        self._theatre = on
        if not on:
            ctrl = getattr(self, 'ctrl', None)
            self._pad_suppressed = bool(ctrl and ctrl.pads.physical)
        opening = None
        if on:
            opening = self.cover_theatre_intro()        # over the switch to full screen too
            self.desk_search.close_search()
            self._was_state = self.windowState() & ~Qt.WindowState.WindowMinimized
            self.theatre.set_facts(self._smart_facts())
            self.theatre.set_games([g for g in self._games if not g.get('hidden')])

            if self.config.get('news', True) and not self.newspage._loaded:
                self.newspage.refresh()           # the game page's News card (CLI-cached)
            self.shell.setCurrentWidget(self.theatre)
            self.showFullScreen()
            self.hints.setStyleSheet(self.restyler.sheet('theatre'))
            self.sheet.close_sheet(restore=False)
            self.focus_ring.scale = 1.5
            self.focus_ring.nudge()
            self.cursor_hider.start()
            self._on_activity()                   # the screensaver clock starts
            self._read_power_caps()               # the quick menu's POWER rows
            self._feed_theatre_week()
            self._feed_theatre_insights()
            self.background.set_wash(True)        # w-65: the tint follows focus, low wash
            self._sync_ribbon()
            if now_playing(self._games) is not None:
                self.theatre.ribbon_home()        # the Ribbon: on Now playing (w-108)
            self.theatre.refresh_tint()
            self.sounds.preload()
        else:
            if self.intro is not None:
                self.intro.stop()
            self._idle_timer.stop()
            self.attract.stop()
            self.cursor_hider.stop()
            self.theatre_sheet.close_sheet(restore=False)
            self.theatre_settings.close_sheet(restore=False)
            self.quick.close_menu(restore=False)
            self.theatre.trailer.stop()
            self.theatre.reader.hide()
            self.theatre.search.setVisible(False)
            self.theatre.details.setVisible(False)
            self.theatre.pages.setEnabled(True)
            self.theatre.tabs.setEnabled(True)
            self.shell.setCurrentWidget(self.desk)
            self.sounds.release()                 # Theatre only: let go of the device
            if (t := getattr(self, '_event_timer', None)) is not None and t.isActive():      # an offer or restore held back by Theatre (w-238)
                QTimer.singleShot(1500, lambda: alive(self)
                                  and self.check_events(profile.today(), force=True))
            self.background.set_wash(False)
            self._sync_ribbon()
            art = self.dashboard.stage.art
            self.background.set_tint(self._game_tint(art.game if art.on_art() else None))
            self.hints.setStyleSheet(self.restyler.sheet('desk'))
            self.focus_ring.scale = 1.0
            was = self._was_state
            if not was & Qt.WindowState.WindowFullScreen:
                self.setWindowState(was)         # maximised stays maximised
        self._sync_hints()
        if on:
            self._feed_theatre_friends()
        self._sync_presence()                     # w-82: Home is a different Home now
        # anim_ms: a wall-clock 80 ms outlived the tests that left Theatre and
        # moved the focus inside whichever test ran next (CI, 0.5.2).
        QTimer.singleShot(anim_ms(80), lambda: alive(self) and focus_and_reveal(self.default_focus()))
        if opening is not None:
            QTimer.singleShot(0, lambda: alive(opening) and opening.play())

    # Actions that open a page of the desktop app: Theatre steps aside first,
    # or they'd happen invisibly behind it.
    DESK_ACTIONS = ('artwork', 'settings', 'view-log', 'uninstall')

    def _theatre_action(self, act, game):
        if act == 'resume':
            self.resume_game(game)
            return
        if act == 'quit-game':                       # the spotlight, or Options on its page
            self._ask_quit_game(game, self.theatre_sheet)
            return
        if act in self.DESK_ACTIONS:
            self.set_theatre(False)
        self.on_game_action(act, game)

    def _ask_quit_game(self, g: dict, where):
        """Quit game asks first, with Cancel focused and the game named: in
        the quick menu when it came from there, else in Theatre's modal."""
        name = g.get('display_name', g['slug'])
        title, text = f"Quit {name}?", "Anything you haven't saved will be lost."
        if where is self.quick:
            where.ask(title, text, "Quit game", G['stop'], lambda: self.stop_game(g))
            self._update_hints()
        else:
            self.confirm(title, text, "Quit game", lambda: self.stop_game(g))

    def _a_label(self, f) -> str:
        game = f.game if isinstance(f, GameTile) else {}
        return "Play" if self.prefs.controls['pad_a'] == 'play' and game \
            and can_quick_play(game) else "Open"

    def _ribbon_hints(self) -> list:
        """The hint bar for the Ribbon's focused item (w-108)."""
        th = self.theatre
        it = th.ribbon.current()
        cat = th.ribbon.state.cat
        hints = []
        if it is not None:
            g = th._ribbon_game(it)
            if it.kind == 'game':
                hints = [('a', 'Resume' if it.primary == 'resume' else
                          'Play' if th.a_plays and g and can_quick_play(g) else 'Open'),
                         ('x', 'Options')]
            elif it.kind == 'setting' and steps_in_place(th.ribbon.state, th.ribbon.cats):
                # Inside a settings group (w-145): Left/Right change it in place.
                return ([('← → A', 'Change')] if it.primary == 'step' else []) + [
                    ('↕', 'Choose'), ('x', 'More'), ('b', 'Back'), ('Menu', 'Quick menu')]
            elif it.kind == 'setting':
                hints = ([('a', 'Change')] if it.primary == 'step' else []) + [('x', 'More')]
            elif it.key.startswith('friend:'):
                hints = [('a', 'Open'), ('x', 'Options')] if g is not None else \
                    [('a', 'Options')]
            elif it.kind == 'folder':
                hints = [('a', 'Open')] + ([('x', 'See all')] if it.key.startswith('col:')
                                           else [])
            elif it.kind == 'news':
                hints = [('a', 'Read'), ('x', 'Options')]
            elif it.kind == 'deal':
                hints = [('a', 'Options')]
            elif it.kind == 'download':
                from .downloads import PRIMARY_LABELS
                row = next((r for r in getattr(self, '_theatre_rows', None) or ()
                            if f"dl:{r['key']}" == it.key), None)
                hints = [('a', row['label'] if row else PRIMARY_LABELS.get(it.primary[3:],
                                                                           'Options')),
                         ('x', 'Options')]
            elif it.primary == 'sheet':
                hints = [('a', 'Sort & filter')]
            elif it.primary == 'all_settings':
                hints = [('a', 'All settings')]
            elif it.primary != 'none':
                hints = [('a', 'Open')]
        if th.moment_banner.isVisible():
            hints.append(('View', f"Show {th.moment_banner.name}" if th.moment_banner.name
                          else "Show it"))
        elif cat == 'library':
            hints.append(('View', 'Sort & filter'))
        if th.ribbon.depth():
            hints.append(('b', 'Back'))
        elif cat != 'home':
            hints.append(('b', 'Home'))
        return hints + [('y', 'Search'), ('LB RB', 'Category'), ('Menu', 'Quick menu')]

    def _sync_hints(self):
        """Button hints are for a controller: always in Theatre, and on the
        desktop only while a pad is what's being used."""
        ctrl = getattr(self, 'ctrl', None)
        show = self._theatre or (self.input.mode == 'pad' and bool(ctrl and ctrl.pads.pads))
        self.hints.setVisible(show)
        self._update_hints()

    def _update_hints(self):
        if not self.hints.isVisible():
            return
        f = QApplication.focusWidget()
        if self._theatre and self.quick.isVisible():
            self.hints.show_hints([('a', 'Select'), ('b', 'Cancel')]
                                  if self.quick.state == 'confirm' else
                                  [('a', 'Select'), ('b', 'Close'), ('Menu', 'Close')])
            return
        modal = self._open_modal()
        if modal is not None:
            if modal.scope() is not modal:             # the keyboard, typing for its field
                self.hints.show_hints([('a', 'Type'), ('x', 'Delete'), ('y', 'Space'),
                                       ('b', 'Close')])
            elif isinstance(f, FriendToggle):          # Play together (w-83): A ticks
                self.hints.show_hints([('a', 'Remove' if f.isChecked() else 'Add'),
                                       ('b', 'Cancel')])
            elif self.room.picking():                  # Make room (w-192): A ticks, Y removes
                tile = isinstance(f, RoomTile)
                self.hints.show_hints(
                    [('a', ("Can't go" if f.locked else 'Untick' if f.on else 'Tick')
                      if tile else 'Select')]
                    + ([('y', modal.primary.text().replace('&&', '&'))]
                       if modal.primary.isVisible() and modal.primary.isEnabled() else [])
                    + [('b', modal.btn_cancel.text())])
            else:
                self.hints.show_hints([('a', 'Type' if f is not None and f is modal.field
                                        else 'Select'), ('b', 'Cancel')])
            return
        if self._theatre and self.theatre_settings.isVisible():
            self.hints.show_hints([('a', 'Change'), ('← →', 'Adjust'), ('b', 'Done')]
                                  if isinstance(f, CouchRow) else
                                  [('a', 'Open'), ('b', 'Done')])
            return
        if self._open_sheet() is not None:
            self.hints.show_hints([('a', 'Select'), ('b', 'Close')])
            return
        if self._filter_open() or self._card_menu_open():
            self.hints.show_hints([('a', 'Select'), ('b', 'Close'), ('View', 'Close')])
            return
        if not self._theatre and self.desk_search.isVisible():
            self.hints.show_hints(([('a', 'Open')] if isinstance(f, GameTile) else
                                   [('a', 'Type')]) + [('x', 'Delete'), ('y', 'Space'),
                                                       ('b', 'Close')])
            return
        if self._theatre:
            th = self.theatre
            if th.trailer.isVisible():
                self.hints.show_hints([('b', 'Close')])
                return
            if th.reader.isVisible():
                r = th.reader
                hints = ([('a', 'Show game')] if r.btn_game.isVisible() else []) \
                    + [('x', 'Options'), ('LB RB', 'Previous / next'), ('b', 'Close')]
                self.hints.show_hints(hints)
                return
            if th.search.isVisible():
                hints = ([('a', 'Open')] if isinstance(f, GameTile) else [('a', 'Type')]) \
                    + [('x', 'Delete'), ('y', 'Space'), ('b', 'Close')]
                self.hints.show_hints(hints)
                return
            if th.details.isVisible():                  # stage, drawer or reader
                hints = th.details.hints(f)
                if not th.details.expanded():
                    hints.append(('Menu', 'Quick menu'))
                self.hints.show_hints(hints)
                return
            if f is th.ribbon:                          # w-108
                self.hints.show_hints(self._ribbon_hints())
                return
            if f is th.week_card:
                hints = ([('a', f"Open {f.game_name}")] if f.game_name else []) + [('b', 'Home')]
            elif f is not None and th.hero.isAncestorOf(f):
                # The spotlight on Home: the game that has focus in "Jump back in".
                pinned = th.hero.is_pinned()
                hints = [('a', ('Resume' if pinned else 'Play') if f is th.hero.btn else
                          'Quit game' if pinned and f is th.hero.btn_details else 'Open'),
                         ('x', 'Options'), ('↓', 'Your games')]
            elif isinstance(f, GameTile) and getattr(f, 'cat_key', None):   # a Library row
                hints = [('a', self._a_label(f)), ('x', 'See all'), ('b', 'Home')]
            elif isinstance(f, GameTile):
                hints = [('a', self._a_label(f)), ('x', 'Options'), ('b', 'Home')]
            elif isinstance(f, TheatreCard) and f.kind == 'friends':       # w-82, Home
                hints = ([('a', 'Open'), ('x', 'Options')] if th._friend_game(f) is not None
                         else [('a', 'Options')]) + [('b', 'Home')]
            elif th.tabs.current() == 'discover' and isinstance(f, (TheatreCard, TheatreSetupCard)):
                hints = [('a', 'Read' if isinstance(f, TheatreCard) and f.kind == 'news'
                          else 'Options' if isinstance(f, TheatreCard) else 'Open Settings'),
                         ('x', 'Options' if isinstance(f, TheatreCard) else 'Hide'), ('b', 'Home')]
            elif th.tabs.current() in ('discover', 'downloads'):
                hints = [('b', 'Home')]                 # nothing here to act on
            else:
                hints = [('a', 'Select'), ('b', 'Home')]
            if th.tabs.current() == 'downloads':
                from .downloads import PRIMARY_LABELS
                if isinstance(f, TheatreDownloadRow):
                    hints = [('a', f.r.get('label') or PRIMARY_LABELS.get(f.r['primary'],
                                                                          'Options')),
                             ('x', 'Options'), ('b', 'Home')]
                else:
                    hints = [('b', 'Home')]
            page = th.category_open()                   # a category page (w-100)
            if page and hints and hints[-1] == ('b', 'Home'):
                hints[-1] = ('b', 'Back')
            if th.moment_banner.isVisible():
                hints.insert(-1, ('View', f"Show {th.moment_banner.name}" if th.moment_banner.name
                                  else "Show it"))
            elif page:
                hints.insert(-1, ('View', 'Sort'))
            elif th.tabs.current() == 'library':
                hints.insert(-1, ('View', 'Sort & filter'))
            if th.layout_mode == 'ribbon' and hints and hints[-1] == ('b', 'Home'):
                hints[-1] = ('b', 'Back')               # a page opened from the Ribbon
            hints += [('y', 'Pick for me' if page else 'Search'),
                      ('LB RB', 'Category' if th.layout_mode == 'ribbon' else 'Tabs'),
                      ('Menu', 'Quick menu')]
            self.hints.show_hints(hints)
            return
        if isinstance(f, GameTile) or isinstance(f, ListView):
            hints = [('a', self._a_label(f)), ('x', 'Menu'), ('y', 'Search'), ('b', 'Back')]
        elif isinstance(f, DealCard):
            hints = [('a', f.primary_label), ('x', 'Links'), ('b', 'Back')]
        elif isinstance(f, DealSpotlight):
            hints = [('a', "Open deal"), ('x', 'Options'), ('b', 'Back')]
        elif f is not None and self.details.isAncestorOf(f):
            hints = [('a', 'Select'), ('b', 'Back to game'), ('x', 'Menu')]
        elif isinstance(f, QLineEdit):
            hints = ([('a', 'Keyboard')] if not f.isReadOnly() and self._steam_up() else []) \
                + [('b', 'Back')]
        else:
            hints = [('a', 'Select'), ('b', 'Back')]
        hints += [('LB RB', 'Pages')]
        if self.current() == self.LIBRARY:
            hints.append(('View', 'Switch view' if self._category_open() else 'Filter'))
        hints.append(('Menu', 'Theatre mode'))
        self.hints.show_hints(hints)


# Siblings, imported last: they import this module too, and every use
# below is inside a method, so the cycle resolves at call time.
from .dashboard import mark_duplicates  # noqa: E402
from .deals import DealCard, DealSpotlight  # noqa: E402
from .friends import FriendToggle  # noqa: E402
from .gameinfo import can_quick_play, now_playing  # noqa: E402
from .input import focus_and_reveal  # noqa: E402
from .jobs import in_thread  # noqa: E402
from .make_room import RoomTile  # noqa: E402
from .quickmenu import QuickRow  # noqa: E402
from .library import ListView  # noqa: E402
from .ribbon_model import steps_in_place  # noqa: E402
from .theatre import TheatreDownloadRow  # noqa: E402
from .theatre_discover import TheatreCard, TheatreSetupCard  # noqa: E402
from .theatre_settings import CouchRow  # noqa: E402
from .tiles import GameTile  # noqa: E402
