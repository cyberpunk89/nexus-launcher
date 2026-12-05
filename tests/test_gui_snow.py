"""Snowfall (w-177): the gate, the flake model, the layer (no timer when still,
dirty region only, stops when hidden) and the window's say-so. Offscreen;
nothing waits on a real timer: the clock is patched and `_tick` driven."""

import random
import unittest
from unittest import mock

try:
    from test_gui_layout import nx, stop_leftovers
except ImportError:             # run as tests.<module>
    from tests.test_gui_layout import nx, stop_leftovers
from tests.patching import set_gui  # noqa: E402
try:
    from test_gui_ribbon import _RibbonWindow
except ImportError:
    from tests.test_gui_ribbon import _RibbonWindow

if nx is not None:
    from PyQt6.QtCore import QEvent, QPoint, QRect, Qt
    from PyQt6.QtGui import QRegion
    from PyQt6.QtWidgets import QApplication, QWidget
    from nexus.gui import art, motion as motion_mod, snow
    from nexus.gui.theme import LOOK, P


class SnowGate(unittest.TestCase):
    def test_mode_table(self):
        m = lambda on=True, awake=True, motion=True, glow=1.0, contrast=False: \
            snow.snow_mode(on, awake, motion=motion, glow=glow, contrast=contrast)  # noqa: E731
        self.assertEqual(m(), 'run')
        self.assertEqual(m(on=False), 'none')
        self.assertEqual(m(glow=0.0), 'none')               # Glow off
        self.assertEqual(m(contrast=True), 'none')          # High contrast
        self.assertEqual(m(motion=False), 'still')          # reduced motion
        self.assertEqual(m(awake=False), 'still')           # not awake: painted once
        self.assertEqual(m(on=False, motion=False), 'none')
        self.assertEqual(m(glow=0.0, awake=False), 'none')


@unittest.skipIf(nx is None, "PyQt6 not available")
class SnowField(unittest.TestCase):
    def test_count_by_area_capped(self):
        self.assertEqual(len(snow.flake_field(1920, 1080, 1)), 90)      # capped
        self.assertEqual(len(snow.flake_field(1440, 500, 1)), 40)
        self.assertEqual(len(snow.flake_field(100, 100, 1)), 0)
        self.assertEqual(len(snow.flake_field(0, 0, 1)), 0)
        a, b = snow.flake_field(800, 600, 7), snow.flake_field(800, 600, 7)
        self.assertEqual([(f.x, f.y, f.r) for f in a], [(f.x, f.y, f.r) for f in b])
        for f in a:
            self.assertTrue(0.8 <= f.r <= 3.2 and 0.25 <= f.a <= 0.75
                            and 10 <= f.v <= 40 and 0 <= f.x <= 800 and 0 <= f.y <= 600)

    def test_advance_respawns_above_fade(self):
        fl = snow.flake_field(800, 600, 3)
        rng = random.Random(5)
        fl[0].y = 599.5
        fl[0].v = 40
        snow.advance(fl, 1.0, 800, 600, rng)
        self.assertLess(fl[0].y, 0)                                     # back above the top
        self.assertTrue(0 <= fl[0].x <= 800)
        y0 = [f.y for f in fl[1:]]
        snow.advance(fl, 0.1, 800, 600, rng)
        self.assertTrue(all(f.y >= y or f.y < 0 for f, y in zip(fl[1:], y0)))   # falls

    def test_flake_past_the_floor_respawns_above_zero(self):
        fl = snow.flake_field(800, 600, 3)
        fl[0].y, fl[0].v = 359.5, 40
        snow.advance(fl, 1.0, 800, 600, random.Random(5), floor=360)
        self.assertLess(fl[0].y, 0)
        fl[1].y, fl[1].v = 100, 10
        snow.advance(fl, 0.1, 800, 600, random.Random(5), floor=360)
        self.assertGreater(fl[1].y, 100)                                # above the floor: falls on

    def test_rect_union_is_per_flake(self):
        fl = snow.flake_field(800, 600, 3)
        old = snow.positions(fl)
        snow.advance(fl, 0.066, 800, 600, random.Random(1))
        rects = snow.dirty_rects(old, fl)
        self.assertGreaterEqual(len(rects), len(fl))
        everything = QRect()
        for r in rects:
            everything = everything.united(r)
        self.assertLess(sum(r.width() * r.height() for r in rects),
                        everything.width() * everything.height() / 10)  # not one bounding box
        for (ox, oy), f, in zip(old, fl):
            if f.y > 0 and abs(f.y - oy) < 50:                          # a normal step
                dx, dy = snow.draw_x(f), f.y
                self.assertTrue(any(r.contains(int(ox), int(oy)) and r.contains(int(dx), int(dy))
                                    for r in rects))


@unittest.skipIf(nx is None, "PyQt6 not available")
class SnowLayerTest(unittest.TestCase):
    def setUp(self):
        self.host = QWidget()
        self.host.resize(1200, 700)
        self.layer = snow.SnowLayer(self.host)
        self.host.show()
        self.addCleanup(self.host.deleteLater)
        QApplication.processEvents()

    def test_ignores_mouse_and_focus(self):
        L = self.layer
        self.assertTrue(L.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents))
        self.assertTrue(L.testAttribute(Qt.WidgetAttribute.WA_NoSystemBackground))
        self.assertEqual(L.focusPolicy(), Qt.FocusPolicy.NoFocus)
        self.assertEqual(L.size(), self.host.size())
        self.host.resize(900, 500)
        QApplication.processEvents()
        self.assertEqual(L.size(), self.host.size())                    # follows its host

    def test_still_has_no_timer(self):
        L = self.layer
        L.set_mode('still')
        self.assertTrue(L.isVisible())
        self.assertFalse(L._timer.isActive())
        self.assertGreater(len(L._flakes), 0)
        L.grab()                                                        # paints without a timer
        L.set_mode('none')
        self.assertFalse(L.isVisible())
        self.assertFalse(L._timer.isActive())

    def test_run_updates_region_only(self):
        L = self.layer
        seen = []
        L.update = lambda *a: seen.append(a)
        clock = [100.0]
        with mock.patch.object(snow.time, 'monotonic', lambda: clock[0]):
            L.set_mode('run')
            self.assertTrue(L._timer.isActive())
            clock[0] += 0.066
            L._tick()
        self.assertEqual(len(seen), 1)
        reg = seen[0][0]
        self.assertIsInstance(reg, QRegion)
        area = 16 * sum(reg.contains(QPoint(x, y))                 # sampled: PyQt has no rects()
                        for x in range(0, L.width(), 4) for y in range(0, L.height(), 4))
        self.assertLess(area, L.width() * L.height() / 20)
        self.assertLess(area, reg.boundingRect().width() * reg.boundingRect().height() / 5)
        self.assertGreater(area, 0)
        L.set_mode('still')
        self.assertFalse(L._timer.isActive())

    def test_stage_layer_paints_nothing_below_its_floor(self):
        L = snow.SnowLayer(self.host, fade=0.4, clip=False)
        L.set_mode('still')
        floor = L._floor()
        self.assertAlmostEqual(floor, 0.6 * L.height())
        for f in L._flakes:
            f.y = floor + 10 + f.r
        img = L.grab().toImage()
        for y in range(int(floor), L.height(), 7):
            for x in range(0, L.width(), 7):
                self.assertEqual(img.pixelColor(x, y).alpha(), 0)
        for f in L._flakes:
            f.y = floor * 0.7
        before = L.grab().toImage()
        self.assertTrue(any(before.pixelColor(x, y).alpha() for y in range(0, int(floor))
                            for x in range(0, L.width(), 3)))

    def test_resize_keeps_the_field_unless_the_count_changes(self):
        L = self.layer
        L.set_mode('still')
        first = L._flakes
        self.host.resize(1205, 700)                                     # same count (46)
        QApplication.processEvents()
        self.assertIs(L._flakes, first)
        self.assertTrue(all(0 <= f.x <= 1205 for f in first))
        self.host.resize(400, 300)                                      # fewer flakes
        QApplication.processEvents()
        self.assertIsNot(L._flakes, first)

    def test_hidden_stops_timer(self):
        L = self.layer
        L.set_mode('run')
        self.assertTrue(L._timer.isActive())
        self.host.hide()
        L._tick()
        self.assertFalse(L._timer.isActive())

    def test_light_snow_token(self):
        from nexus.gui.theme import apply_appearance
        apply_appearance({'theme': 'rose-pine', 'snow': True})
        self.assertEqual(P['snow'], P['on_art'])
        self.assertTrue(LOOK['snow'])
        apply_appearance({'theme': 'dawn'})
        self.assertEqual(P['snow'], '#7d93b0')
        self.assertFalse(LOOK['snow'])
        apply_appearance({})


@unittest.skipIf(nx is None, "PyQt6 not available")
class SnowWindow(_RibbonWindow):
    """The window's say-so: timers run only while a host is awake."""

    def _festive(self, **extra):
        self.win.set_appearance({**self.win.prefs.appearance, **nx.PRESETS['festive'][1], **extra},
                                save=False)
        QApplication.processEvents()

    def _runs(self):
        return self.win._snow_stage._timer.isActive(), self.win._snow_theatre._timer.isActive()

    def test_timer_runs_only_when_awake(self):
        w = self.win
        K = Qt.ApplicationState
        with mock.patch.object(motion_mod, 'MOTION', True):
            w.go(w.HOME)
            self._festive()
            w._ribbon_app_state(K.ApplicationActive)
            self.assertEqual(self._runs(), (True, False))              # desk Home: the Stage
            w._ribbon_app_state(K.ApplicationInactive)
            self.assertEqual(self._runs(), (False, False))
            self.assertTrue(w._snow_stage.isVisible())                 # still, painted once
            w._ribbon_app_state(K.ApplicationActive)
            w.go(w.LIBRARY)
            self.assertEqual(self._runs(), (False, False))             # another page: no timer
            w.go(w.HOME)
            self.assertEqual(self._runs(), (True, False))
            w._playing = {'alpha'}
            w._sync_ribbon()
            self.assertEqual(self._runs(), (False, False))             # a game runs
            w._playing = set()
            w._sync_ribbon()
            self.assertEqual(self._runs(), (True, False))
            for look in ({'glow': 0.0}, {'contrast': True}):           # Glow off, High contrast
                with mock.patch.dict(LOOK, look):
                    w._sync_ribbon()
                    self.assertEqual(self._runs(), (False, False), look)
                    self.assertFalse(w._snow_stage.isVisible(), look)
                w._sync_ribbon()
            self.assertEqual(self._runs(), (True, False))
            # Theatre: its layer runs, the Stage's is hidden with the desk.
            w.activateWindow()
            w.set_theatre(True)
            w._ribbon_app_state(K.ApplicationActive)
            QApplication.processEvents()
            self.assertEqual(self._runs(), (False, True))
            ov = w.theatre_sheet
            with mock.patch.object(type(ov), 'isVisible', lambda self: self is ov):
                w._sync_ribbon()
                self.assertEqual(self._runs(), (False, False))         # a sheet over Theatre
            w._sync_ribbon()
            self.assertEqual(self._runs(), (False, True))
            w.set_theatre(False)
            self.assertEqual(self._runs(), (True, False))

    def test_theatre_overlays_stay_above_the_snow(self):
        w = self.win
        with mock.patch.object(motion_mod, 'MOTION', True):
            self._festive()
            w.activateWindow()
            w.set_theatre(True)
            w._ribbon_app_state(Qt.ApplicationState.ApplicationActive)
            QApplication.processEvents()
            self.assertTrue(w._snow_theatre.isVisible())
            ov = w.theatre_sheet
            with mock.patch.object(type(ov), 'isVisible', lambda self: self is ov):
                w._sync_snow()
                self.assertFalse(w._snow_theatre.isVisible())           # hidden, not on top
                self.assertEqual(self._runs(), (False, False))
            w._sync_snow()
            self.assertTrue(w._snow_theatre.isVisible())
            top = w.theatre.children()[-1]
            w._sync_snow()                                              # no raise on every sync
            self.assertIs(w.theatre.children()[-1], top)
            m = w.theatre_modal
            with mock.patch.object(type(m), 'isVisible', lambda self: self is m):
                w._sync_snow()
                self.assertFalse(w._snow_theatre.isVisible())           # the Theatre modal
            w._sync_snow()
            self.assertEqual(self._runs(), (False, True))
            w.set_theatre(False)

    def test_no_motion_paints_still(self):
        w = self.win
        with mock.patch.object(motion_mod, 'MOTION', False):
            self._festive()
            self.assertEqual(self._runs(), (False, False))
            self.assertTrue(w._snow_stage.isVisible())
            self.assertEqual(w._snow_stage._mode, 'still')
            w._snow_stage.grab()

    def test_off_hides_both(self):
        self._festive(snow=False)
        self.assertFalse(self.win._snow_stage.isVisible())
        self.assertFalse(self.win._snow_theatre.isVisible())

    def test_snow_only_change_skips_restyle(self):
        w = self.win
        w.set_appearance({**w.prefs.appearance, 'snow': False}, save=False)
        with mock.patch.object(w.restyler, 'restyle') as restyle, \
                mock.patch.object(w.prefs, 'save') as save:
            w.set_appearance({**w.prefs.appearance, 'snow': True})
            self.assertFalse(restyle.called)
            self.assertTrue(save.called)
            self.assertTrue(LOOK['snow'])
            self.assertTrue(w.prefs.appearance['snow'])
            self.assertTrue(w._snow_stage.isVisible())
            w.set_appearance({**w.prefs.appearance, 'snow': False}, save=False)
            self.assertFalse(restyle.called)
            self.assertFalse(w._snow_stage.isVisible())
            w.set_appearance({**w.prefs.appearance, 'glow': 'vivid', 'snow': True}, save=False)
            self.assertTrue(restyle.called)                           # anything else: the full path
