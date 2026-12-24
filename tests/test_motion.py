"""Motion engine (w-216..): the level and anim_ms, the tokens, tween, and a
source guard against bare durations. Offscreen; no real timer is waited on."""

import re
import unittest
from pathlib import Path
from unittest import mock

import tests.sandbox  # noqa: E402,F401  (HOME -> a temp dir; before any nexus import)

try:
    from test_gui_layout import nx
except ImportError:             # run as tests.<module>
    from tests.test_gui_layout import nx

if nx is not None:
    from PyQt6.QtCore import QEvent, QObject, Qt, pyqtProperty, pyqtSignal
    from PyQt6.QtWidgets import QApplication, QPushButton, QStackedWidget, QWidget
    from nexus.gui import art, motion
    from nexus.gui.theme import LOOK, MS


@unittest.skipIf(nx is None, 'PyQt6 missing')
class AnimMs(unittest.TestCase):
    def test_off_reduced_full(self):
        with mock.patch.object(motion, 'MOTION', False):
            self.assertEqual(motion.level(), 'off')
            self.assertEqual(motion.anim_ms(200), 0)
            self.assertEqual(motion.anim_ms(200, 'fade'), 0)
            self.assertFalse(motion.on())
        with mock.patch.object(motion, 'MOTION', True):
            with mock.patch.dict(LOOK, {'motion': 'reduced'}):
                self.assertEqual(motion.level(), 'reduced')
                self.assertEqual(motion.anim_ms(200), 0)            # slides, scale, press drop
                self.assertEqual(motion.anim_ms(200, 'fade'), 200)  # fades stay
                self.assertTrue(motion.on())
            with mock.patch.dict(LOOK, {'motion': 'full'}):
                self.assertEqual(motion.level(), 'full')
                self.assertEqual(motion.anim_ms(200), 200)
            with mock.patch.dict(LOOK, {'motion': 'off'}):
                self.assertEqual(motion.level(), 'off')
                self.assertEqual(motion.anim_ms(200, 'fade'), 0)

    def test_env_var_wins(self):
        with mock.patch.object(motion, 'MOTION', False), mock.patch.dict(LOOK, {'motion': 'full'}):
            self.assertEqual(motion.level(), 'off')

    def test_art_reexports_the_same_function(self):
        self.assertIs(art.anim_ms, motion.anim_ms)
        with mock.patch.object(motion, 'MOTION', True):
            self.assertEqual(art.anim_ms(50), 50)


@unittest.skipIf(nx is None, 'PyQt6 missing')
class Level(unittest.TestCase):
    def test_reads_look_and_env_wins(self):
        from nexus.gui.theme import apply_appearance, normalize_appearance
        keep = dict(LOOK)
        try:
            ap = apply_appearance({**nx.APPEARANCE_DEFAULT, 'motion': 'reduced'})
            self.assertEqual(ap['motion'], 'reduced')
            self.assertEqual(LOOK['motion'], 'reduced')
            with mock.patch.object(motion, 'MOTION', True):
                self.assertEqual(motion.level(), 'reduced')
            with mock.patch.object(motion, 'MOTION', False):
                self.assertEqual(motion.level(), 'off')
        finally:
            LOOK.update(keep)

    def test_normalize_keeps_motion_and_defaults(self):
        from nexus.gui.theme import APPEARANCE_DEFAULT, normalize_appearance
        self.assertEqual(APPEARANCE_DEFAULT['motion'], 'full')
        self.assertEqual(normalize_appearance({})['motion'], 'full')       # an old library.json
        self.assertEqual(normalize_appearance({'motion': 'bogus'})['motion'], 'full')
        for v in ('full', 'reduced', 'off'):
            self.assertEqual(normalize_appearance({'motion': v})['motion'], v)


@unittest.skipIf(nx is None, 'PyQt6 missing')
class Tokens(unittest.TestCase):
    QUICK = {'fast', 'base', 'slow', 'press', 'exit'}     # popups, toast, focus, Play: 1x

    def test_quick_tokens_stay_under_300ms(self):
        self.assertLessEqual(self.QUICK, set(MS))
        for k in self.QUICK:
            with self.subTest(token=k):
                self.assertLess(MS[k], 300)

    def test_calm_set_is_the_picked_one(self):
        # The Motion Lab picks (2026-12-05): 4x for big switches, 2x for most others.
        self.assertEqual({k: MS[k] for k in set(MS) - self.QUICK}, {
            'page': 480, 'theatre_tab': 640, 'theatre_lag': 160, 'switch': 480, 'segment': 360,
            'hover': 480, 'tile_press': 280, 'tile_release': 400, 'shelf': 640, 'hero': 900,
            'ribbon': 664, 'details': 520, 'tint': 1600, 'progress': 900, 'wheel': 4800,
            'ticket': 220, 'record': 300,      # event kit (w-224/w-225): the spec's own timings
        'crack': 150, 'heal': 1200, 'drip': 900})   # Vespers (w-238): crack, heal, drip


if nx is not None:
    class _Knob(QObject):
        changed = pyqtSignal()

        def __init__(self):
            super().__init__()
            self._v = 0.0

        def _get(self):
            return self._v

        def _set(self, v):
            self._v = v
            self.changed.emit()
        value = pyqtProperty(float, _get, _set)


if nx is not None:
    class _PressKnob(QObject):
        def __init__(self):
            super().__init__()
            self._p = 0.0

        def _get(self):
            return self._p

        def _set(self, v):
            self._p = v
        pressT = pyqtProperty(float, _get, _set)


@unittest.skipIf(nx is None, 'PyQt6 missing')
class Tween(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_zero_ms_sets_end_value_at_once(self):
        k = _Knob()
        with mock.patch.object(motion, 'MOTION', False):
            self.assertIsNone(motion.tween(k, 'value', 1.0, 200))
        self.assertEqual(k.value, 1.0)

    def test_reduced_move_snaps_but_fade_runs(self):
        k = _Knob()
        with mock.patch.object(motion, 'MOTION', True), mock.patch.dict(LOOK, {'motion': 'reduced'}):
            self.assertIsNone(motion.tween(k, 'value', 1.0, 200, 'move'))
            self.assertEqual(k.value, 1.0)
            a = motion.tween(k, 'value', 0.0, 200, 'fade')
            self.assertIsNotNone(a)
            a.stop()

    def test_anim_is_child_and_reused(self):
        k = _Knob()
        with mock.patch.object(motion, 'MOTION', True), mock.patch.dict(LOOK, {'motion': 'full'}):
            a = motion.tween(k, 'value', 1.0, 200)
            b = motion.tween(k, 'value', 0.0, 200)
            self.assertIs(a, b)
            self.assertIs(a.parent(), k)
            self.assertEqual(a.endValue(), 0.0)
            self.assertEqual(a.duration(), 200)
            a.stop()


@unittest.skipIf(nx is None, 'PyQt6 missing')
class Crossfade(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.parent = QWidget()
        self.parent.resize(300, 200)
        self.host = QStackedWidget(self.parent)
        self.host.setGeometry(10, 10, 200, 150)
        self.host.addWidget(QWidget())
        self.parent.show()
        self.addCleanup(self.parent.deleteLater)

    def ghosts(self):
        self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)
        return self.parent.findChildren(motion._Ghost)

    def test_off_does_not_grab(self):
        with mock.patch.object(motion, 'MOTION', False), \
                mock.patch.object(QWidget, 'grab', side_effect=AssertionError('grabbed')):
            with motion.crossfade(self.host):
                pass
        self.assertEqual(self.ghosts(), [])

    def test_reduced_keeps_the_fade(self):
        with mock.patch.object(motion, 'MOTION', True), mock.patch.dict(LOOK, {'motion': 'reduced'}):
            with motion.crossfade(self.host):
                pass
            self.assertEqual(len(self.ghosts()), 1)

    def test_hidden_host_does_not_grab(self):
        self.parent.hide()
        with mock.patch.object(motion, 'MOTION', True), \
                mock.patch.object(QWidget, 'grab', side_effect=AssertionError('grabbed')):
            with motion.crossfade(self.host):
                pass

    def test_ghost_is_parented_transparent_nofocus(self):
        with mock.patch.object(motion, 'MOTION', True), mock.patch.dict(LOOK, {'motion': 'full'}):
            with motion.crossfade(self.host):
                self.host.setCurrentIndex(0)
            (g,) = self.ghosts()
        self.assertIs(g.parentWidget(), self.parent)               # a sibling, never parentless
        self.assertFalse(g.isWindow())
        self.assertTrue(g.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents))
        self.assertEqual(g.focusPolicy(), Qt.FocusPolicy.NoFocus)
        self.assertEqual(g.geometry(), self.host.geometry())

    def test_second_crossfade_replaces_ghost(self):
        with mock.patch.object(motion, 'MOTION', True), mock.patch.dict(LOOK, {'motion': 'full'}):
            with motion.crossfade(self.host):
                pass
            first = self.ghosts()[0]
            with motion.crossfade(self.host):
                pass
            now = self.ghosts()
        self.assertEqual(len(now), 1)
        self.assertIsNot(now[0], first)

    def test_ghost_deleted_when_done(self):
        with mock.patch.object(motion, 'MOTION', True), mock.patch.dict(LOOK, {'motion': 'full'}):
            with motion.crossfade(self.host):
                pass
            (g,) = self.ghosts()
            g._anim.stop()
            g._anim.finished.emit()
        self.assertEqual(self.ghosts(), [])

    def test_host_dying_mid_fade_is_safe(self):
        with mock.patch.object(motion, 'MOTION', True), mock.patch.dict(LOOK, {'motion': 'full'}):
            with motion.crossfade(self.host):
                pass
            (g,) = self.ghosts()
            self.host.deleteLater()
            self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)
            g._anim.finished.emit()                                 # no exception
            g.update()

    def test_state_change_inside_is_immediate(self):
        seen = []
        with mock.patch.object(motion, 'MOTION', True), mock.patch.dict(LOOK, {'motion': 'full'}):
            with motion.crossfade(self.host):
                seen.append(self.host.count())
            seen.append(self.host.count())
        self.assertEqual(seen, [1, 1])


@unittest.skipIf(nx is None, 'PyQt6 missing')
class Pulse(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.btn = QPushButton('Starting…')
        self.btn.resize(120, 40)
        self.btn.show()
        self.addCleanup(self.btn.deleteLater)
        p = mock.patch.object(motion, 'MOTION', True)
        p.start()
        self.addCleanup(p.stop)
        p = mock.patch.dict(LOOK, {'motion': 'full'})
        p.start()
        self.addCleanup(p.stop)

    def child(self):
        return self.btn.findChild(motion._Pulse)

    def test_timer_only_while_on_and_visible(self):
        motion.pulse(self.btn, True)
        c = self.child()
        self.assertTrue(c.timer.isActive())
        motion.pulse(self.btn, True)                     # again: still one child
        self.assertEqual(len(self.btn.findChildren(motion._Pulse)), 1)
        self.btn.hide()                                  # hidden: no timer
        self.assertFalse(c.timer.isActive())
        self.btn.show()
        self.assertTrue(c.timer.isActive())
        motion.pulse(self.btn, False)
        self.assertFalse(c.timer.isActive())
        self.assertTrue(c.isHidden())

    def test_child_is_transparent_and_nofocus(self):
        motion.pulse(self.btn, True)
        c = self.child()
        self.assertTrue(c.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents))
        self.assertEqual(c.focusPolicy(), Qt.FocusPolicy.NoFocus)
        self.assertEqual(c.geometry(), self.btn.rect())

    def test_off_paints_nothing(self):
        with mock.patch.object(motion, 'MOTION', False):
            motion.pulse(self.btn, True)
            motion.press(self.btn)
        self.assertIsNone(self.child())
        self.assertEqual(self.btn.text(), 'Starting…')

    def test_reduced_breathes_instead_of_sweeping(self):
        motion.pulse(self.btn, True)
        self.assertEqual(self.child().mode(), 'sweep')
        with mock.patch.dict(LOOK, {'motion': 'reduced'}):
            self.assertEqual(self.child().mode(), 'breathe')

    def test_press_flash_runs_only_at_full(self):
        motion.press(self.btn)
        c = self.child()
        self.assertTrue(c.isVisible())
        self.assertGreater(c.flashT, 0.0)
        c._clear_flash()
        self.assertTrue(c.isHidden())
        with mock.patch.dict(LOOK, {'motion': 'reduced'}):
            motion.press(self.btn)
            self.assertTrue(c.isHidden())                # reduced drops press

    def test_flash_on_press_wires_the_pressed_signal(self):
        motion.flash_on_press(self.btn)
        self.btn.pressed.emit()
        self.assertGreater(self.child().flashT, 0.0)
        self.child()._clear_flash()

    def test_press_on_a_pressT_object_tweens_it(self):
        k = _PressKnob()
        motion.press(k, True)
        a = k.findChild(motion.QPropertyAnimation, 'motion:pressT')
        self.assertEqual(a.endValue(), 1.0)
        motion.press(k, False)
        self.assertEqual(a.endValue(), 0.0)
        a.stop()


@unittest.skipIf(nx is None, 'PyQt6 missing')
class SwitchSlide(unittest.TestCase):
    def make(self):
        from nexus.gui.settings import Switch
        sw = Switch()
        self.addCleanup(sw.deleteLater)
        sw.show()
        QApplication.processEvents()
        return sw

    def test_click_animates_setChecked_snaps(self):
        from PyQt6.QtCore import QPropertyAnimation
        with mock.patch.object(motion, 'MOTION', True), mock.patch.dict(LOOK, {'motion': 'full'}):
            sw = self.make()
            sw.setChecked(True)                         # a load: no animation, at the end
            self.assertEqual(sw.t, 1.0)
            self.assertIsNone(sw.findChild(QPropertyAnimation, 'motion:t'))
            sw.blockSignals(True)
            sw.setChecked(False)                        # a blocked load too
            sw.blockSignals(False)
            self.assertEqual(sw.t, 0.0)
            sw.click()                                  # the user: slides
            anim = sw.findChild(QPropertyAnimation, 'motion:t')
            self.assertIsNotNone(anim)
            self.assertEqual(anim.endValue(), 1.0)
            self.assertEqual(anim.duration(), MS['switch'])
            self.assertTrue(sw.isChecked())
            sw.setChecked(False)                        # snaps and stops a running slide
            self.assertEqual(sw.t, 0.0)
            self.assertNotEqual(anim.state(), QPropertyAnimation.State.Running)

    def test_mouse_and_space_move_the_knob(self):
        # A real mouse click reaches QCheckBox::nextCheckState, which calls
        # checkStateSet non-virtually: the knob stayed put until a reload (2026-12-08).
        from PyQt6.QtCore import Qt
        from PyQt6.QtTest import QTest
        for lv in ('full', 'off'):
            with mock.patch.object(motion, 'MOTION', True), mock.patch.dict(LOOK, {'motion': lv}):
                sw = self.make()
                sw.blockSignals(True)
                sw.setChecked(True)
                sw.blockSignals(False)
                QTest.mouseClick(sw, Qt.MouseButton.LeftButton)
                QTest.qWait(MS['switch'] + 150)
                self.assertFalse(sw.isChecked())
                self.assertEqual(sw.t, 0.0, lv)
                sw.setFocus()
                QTest.keyClick(sw, Qt.Key.Key_Space)
                QTest.qWait(MS['switch'] + 150)
                self.assertTrue(sw.isChecked())
                self.assertEqual(sw.t, 1.0, lv)

    def test_off_click_snaps(self):
        with mock.patch.object(motion, 'MOTION', False):
            sw = self.make()
            sw.click()
            self.assertEqual(sw.t, 1.0)
            sw.click()
            self.assertEqual(sw.t, 0.0)


@unittest.skipIf(nx is None, 'PyQt6 missing')
class Strays(unittest.TestCase):
    # variables that are already an anim_ms(...) result or a class token
    ALLOW = re.compile(r'setDuration\((ms|d|wait|self\.SLIDE_MS|anim_ms\(|art\.anim_ms\(|motion\.anim_ms\()')

    def test_no_bare_setDuration_in_gui(self):
        root = Path(nx.__file__).parent
        bad = []
        for f in sorted(root.glob('*.py')):
            for n, line in enumerate(f.read_text().splitlines(), 1):
                if 'setDuration(' in line and not self.ALLOW.search(line[line.index('setDuration('):]):
                    bad.append(f'{f.name}:{n}: {line.strip()}')
        self.assertEqual(bad, [], 'route through anim_ms(MS[...])')

    def test_no_frozen_motion_import(self):
        root = Path(nx.__file__).parent
        bad = [f.name for f in root.glob('*.py')
               if re.search(r'from \.art import[^\n]*\bMOTION\b|art\.MOTION', f.read_text())]
        self.assertEqual(bad, [])


if __name__ == '__main__':
    unittest.main()
