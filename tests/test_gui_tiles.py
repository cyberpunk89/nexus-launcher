"""Tile and card press-in (w-222): left press scales the art in, release
springs back; right and middle do nothing; leaving or hiding resets. Offscreen;
nothing waits on the 90 ms tween (its end value is checked)."""

import unittest
from unittest import mock

import tests.sandbox  # noqa: E402,F401  (HOME -> a temp dir; before any nexus import)

try:
    from test_gui_layout import nx
    from test_gui_category import lib_games
except ImportError:             # run as tests.<module>
    from tests.test_gui_layout import nx
    from tests.test_gui_category import lib_games

if nx is not None:
    from PyQt6.QtCore import QEvent, QPoint, QPropertyAnimation, Qt
    from PyQt6.QtTest import QTest
    from PyQt6.QtWidgets import QApplication
    from nexus.gui import motion
    from nexus.gui.theme import LOOK
    from nexus.gui.tiles import CategoryCard, SpineCard, _Card


@unittest.skipIf(nx is None, 'PyQt6 missing')
class HoverLevelLive(unittest.TestCase):
    def test_hover_duration_follows_the_level_at_hover_time(self):
        tile = nx.GameTile(lib_games(1)[0], width=150)
        self.addCleanup(tile.deleteLater)
        tile.show()
        QApplication.processEvents()
        with mock.patch.object(motion, 'MOTION', True):
            with mock.patch.dict(LOOK, {'motion': 'off'}):
                tile._animate(1.0)                  # the animation is made while Off
                tile._animate(0.0)
            with mock.patch.dict(LOOK, {'motion': 'full'}):
                tile._animate(1.0)
                self.assertGreater(tile._anim.duration(), 0)


@unittest.skipIf(nx is None, 'PyQt6 missing')
class TilePress(unittest.TestCase):
    def setUp(self):
        self.tile = nx.GameTile(lib_games(1)[0], width=150)
        self.addCleanup(self.tile.deleteLater)
        self.tile.show()
        QApplication.processEvents()
        for p in (mock.patch.object(motion, 'MOTION', True),
                  mock.patch.dict(LOOK, {'motion': 'full'})):
            p.start()
            self.addCleanup(p.stop)
        self.seen = []
        self.tile.selected.connect(lambda g, m: self.seen.append('selected'))
        self.pos = QPoint(20, 20)

    def anim(self):
        return self.tile.findChild(QPropertyAnimation, 'motion:pressT')

    def test_left_press_scales_in_and_release_springs_back(self):
        t = self.tile
        self.assertEqual(t.pressT, 0.0)
        QTest.mousePress(t, Qt.MouseButton.LeftButton, pos=self.pos)
        self.assertEqual(self.seen, ['selected'])               # the emit is unchanged
        self.assertEqual(self.anim().endValue(), 1.0)
        self.assertEqual(self.anim().duration(), 280)            # MS['tile_press']
        self.anim().setCurrentTime(self.anim().duration())      # the end of the tween
        self.assertAlmostEqual(t.pressT, 1.0)
        base = t._art_scale()
        QTest.mouseRelease(t, Qt.MouseButton.LeftButton, pos=self.pos)
        self.assertEqual(self.anim().endValue(), 0.0)
        self.assertEqual(self.anim().duration(), 400)            # MS['tile_release']
        self.anim().setCurrentTime(self.anim().duration())
        self.assertAlmostEqual(t.pressT, 0.0)
        self.assertAlmostEqual(base, 1.0 - 0.015)   # hover is a glow now: no zoom, press 0.985

    def test_right_and_middle_press_do_nothing(self):
        for btn in (Qt.MouseButton.RightButton, Qt.MouseButton.MiddleButton):
            QTest.mousePress(self.tile, btn, pos=self.pos)
            QTest.mouseRelease(self.tile, btn, pos=self.pos)
        self.assertEqual(self.tile.pressT, 0.0)
        self.assertIsNone(self.anim())

    def test_leave_while_pressed_resets(self):
        t = self.tile
        QTest.mousePress(t, Qt.MouseButton.LeftButton, pos=self.pos)
        self.anim().setCurrentTime(self.anim().duration())
        QApplication.sendEvent(t, QEvent(QEvent.Type.Leave))
        self.assertEqual(self.anim().endValue(), 0.0)

    def test_hide_resets_at_once(self):
        t = self.tile
        QTest.mousePress(t, Qt.MouseButton.LeftButton, pos=self.pos)
        self.anim().setCurrentTime(self.anim().duration())
        t.hide()
        self.assertEqual(t.pressT, 0.0)
        self.assertNotEqual(self.anim().state(), QPropertyAnimation.State.Running)

    def test_rest_clears_it(self):
        t = self.tile
        t.pressT = 1.0
        t.clearFocus()
        t.rest()
        self.assertEqual(t.pressT, 0.0)

    def test_no_press_without_motion(self):
        for lv in ('off', 'reduced'):
            with self.subTest(level=lv), mock.patch.dict(LOOK, {'motion': lv}):
                QTest.mousePress(self.tile, Qt.MouseButton.LeftButton, pos=self.pos)
                QTest.mouseRelease(self.tile, Qt.MouseButton.LeftButton, pos=self.pos)
                self.assertEqual(self.tile.pressT, 0.0)
        with mock.patch.object(motion, 'MOTION', False):
            QTest.mousePress(self.tile, Qt.MouseButton.LeftButton, pos=self.pos)
            self.assertEqual(self.tile.pressT, 0.0)


@unittest.skipIf(nx is None, 'PyQt6 missing')
class CardPress(unittest.TestCase):
    def setUp(self):
        self.card = SpineCard(150, 200)
        self.card.set_spine('Recent', nx.G['grid'], 'accent', '3 games', lib_games(3))
        self.addCleanup(self.card.deleteLater)
        self.card.show()
        QApplication.processEvents()
        for p in (mock.patch.object(motion, 'MOTION', True),
                  mock.patch.dict(LOOK, {'motion': 'full'})):
            p.start()
            self.addCleanup(p.stop)
        self.pos = QPoint(20, 20)
        self.opened = []
        self.card.opened.connect(lambda: self.opened.append(1))

    def anim(self):
        return self.card.findChild(QPropertyAnimation, 'motion:pressT')

    def test_pressed_card_paints_differently(self):
        rest = self.card.grab().toImage()
        self.card.pressT = 1.0
        self.assertNotEqual(self.card.grab().toImage(), rest)
        self.card.pressT = 0.0
        self.assertEqual(self.card.grab().toImage(), rest)

    def test_shared_by_every_card(self):
        self.assertTrue(issubclass(SpineCard, _Card) and issubclass(CategoryCard, _Card))

    def test_left_press_in_and_release_opens_and_springs_back(self):
        c = self.card
        QTest.mousePress(c, Qt.MouseButton.LeftButton, pos=self.pos)
        self.assertEqual(self.anim().endValue(), 1.0)
        QTest.mouseRelease(c, Qt.MouseButton.LeftButton, pos=self.pos)
        self.assertEqual(self.opened, [1])                      # unchanged
        self.assertEqual(self.anim().endValue(), 0.0)

    def test_right_press_and_leave_and_hide(self):
        c = self.card
        QTest.mousePress(c, Qt.MouseButton.RightButton, pos=self.pos)
        self.assertIsNone(self.anim())
        QTest.mousePress(c, Qt.MouseButton.LeftButton, pos=self.pos)
        QApplication.sendEvent(c, QEvent(QEvent.Type.Leave))
        self.assertEqual(self.anim().endValue(), 0.0)
        QTest.mousePress(c, Qt.MouseButton.LeftButton, pos=self.pos)
        c.hide()
        self.assertEqual(c.pressT, 0.0)


if __name__ == '__main__':
    unittest.main()
