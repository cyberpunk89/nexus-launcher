"""w-224: the ticket-shaped CTA. The face is a pure function (label, stub, role,
accessible name); the widget paints it only while the play_ticket knob is on."""

import unittest
from datetime import datetime, timedelta
from unittest import mock

import tests.sandbox  # noqa: E402,F401  (HOME -> a temp dir; before any nexus import)

try:
    from test_gui_layout import nx
except ImportError:             # run as tests.<module>
    from tests.test_gui_layout import nx

if nx is not None:
    from PyQt6.QtCore import QTimer, QPropertyAnimation
    from PyQt6.QtGui import QColor, QImage
    from PyQt6.QtWidgets import QPushButton, QWidget
    from nexus.gui import motion as motion_mod
    from nexus.gui import ticket as T
    from nexus.gui.theme import EVENT, LOOK

NOW = datetime(2027, 2, 12, 20, 0, 0)


class Face(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if nx is None:
            raise unittest.SkipTest("PyQt6 not available")

    def test_preorder_is_the_partner_colour_with_the_lowest_price_on_the_stub(self):
        f = T.ticket_face('preorder', False, None, NOW, "€41.14")
        self.assertEqual((f.label, f.stub, f.role), ("Pre-order", "Lowest €41.14", 'partner'))

    def test_buy_now_is_the_accent(self):
        f = T.ticket_face('buy', False, None, NOW, "€55.50")
        self.assertEqual((f.label, f.stub, f.role), ("Buy now", "Lowest €55.50", 'accent'))

    def test_no_price_no_stub(self):
        for kind in ('preorder', 'buy'):
            f = T.ticket_face(kind, False, None, NOW, None)
            self.assertEqual(f.stub, '', kind)
            self.assertNotIn("lowest", f.name.lower())

    def test_idle_play_carries_admit_one(self):
        f = T.ticket_face('play', False, None, NOW, None)
        self.assertEqual((f.label, f.stub, f.role), ("Play", "ADMIT ONE", 'accent'))

    def test_on_tour_the_stub_names_tonights_town(self):
        from datetime import date
        from nexus import events
        ev = events.Event('t', "T", date(2027, 1, 1), date(2027, 1, 2), stops=(
            {'place': "Ona", 'year': 1901}, {'place': "Twill", 'year': 1920}))
        with mock.patch.dict(EVENT, {'tour': ev}), \
                mock.patch.object(T.profile, 'today', return_value=date(2027, 1, 2)) as day:
            self.assertEqual(T.ticket_face('play', False, None, NOW, None).stub, "TWILL")
            day.return_value = date(2027, 1, 3)
            self.assertEqual(T.ticket_face('play', False, None, NOW, None).stub, "ADMIT ONE")

    def test_playing_says_now_playing_with_the_elapsed_minutes(self):
        f = T.ticket_face('play', True, NOW - timedelta(minutes=42, seconds=20), NOW, None)
        self.assertEqual((f.label, f.stub), ("NOW PLAYING", "42 MIN"))
        self.assertEqual(f.name, "Now playing, 42 minutes")

    def test_playing_with_no_start_has_no_elapsed(self):
        f = T.ticket_face('play', True, None, NOW, None)
        self.assertEqual((f.label, f.stub), ("NOW PLAYING", ""))
        self.assertEqual(f.name, "Now playing")

    def test_one_minute_is_singular_and_a_clock_step_back_is_zero(self):
        self.assertEqual(T.ticket_face('play', True, NOW - timedelta(minutes=1), NOW, None).name,
                         "Now playing, 1 minute")
        self.assertEqual(T.ticket_face('play', True, NOW + timedelta(minutes=3), NOW, None).stub,
                         "0 MIN")

    def test_accessible_names_read_in_words(self):
        self.assertEqual(T.ticket_face('preorder', False, None, NOW, "€41.14").name,
                         "Pre-order, lowest price €41.14")
        self.assertEqual(T.ticket_face('buy', False, None, NOW, None).name, "Buy now")
        self.assertEqual(T.ticket_face('play', False, None, NOW, None).name, "Play")


MAGENTA = QColor('#ff00ff').rgb()


class Running(unittest.TestCase):
    def test_a_running_games_disabled_ticket_is_not_grey(self):
        if nx is None:
            self.skipTest("PyQt6 not available")
        from nexus.gui.theme import P
        with mock.patch.dict(EVENT['knobs'], play_ticket=True):
            for text, lit in (("Playing", True), ("Play", False)):
                b = T.TicketButton(text)
                self.addCleanup(b.deleteLater)
                b.setEnabled(False)
                b.resize(300, 60)
                b._sync()
                img = b.grab().toImage()
                got = img.pixelColor(img.width() // 12, img.height() // 6).name()
                self.assertEqual(got, QColor(P['accent'] if lit else P['surface_2']).name(), text)


class Widget(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if nx is None:
            raise unittest.SkipTest("PyQt6 not available")

    def setUp(self):
        self.game = {'slug': 'a', 'playing': False}
        p = mock.patch.dict(EVENT['knobs'], {'play_ticket': True})
        p.start()
        self.addCleanup(p.stop)
        self.btn = T.TicketButton("Play", game=lambda: self.game)
        self.addCleanup(self.btn.deleteLater)
        self.btn.resize(240, 46)

    def paint(self):
        img = QImage(self.btn.size(), QImage.Format.Format_ARGB32)
        img.fill(MAGENTA)
        self.btn.render(img, flags=QWidget.RenderFlag.DrawChildren)     # no window background
        return img

    def test_it_stays_a_play_big_push_button_with_its_signals(self):
        self.assertIsInstance(self.btn, QPushButton)
        self.assertEqual(self.btn.objectName(), "PlayBig")
        hit = []
        self.btn.clicked.connect(lambda: hit.append(1))
        self.btn.click()
        self.assertEqual(hit, [1])
        from nexus.gui.motion import _Pulse
        self.assertIsNotNone(self.btn.findChild(_Pulse))        # flash_on_press

    def test_knob_off_paints_the_plain_button(self):
        with mock.patch.dict(EVENT['knobs'], {'play_ticket': False}):
            plain = QPushButton("Play")
            plain.setObjectName("PlayBig")
            plain.resize(self.btn.size())
            self.addCleanup(plain.deleteLater)
            self.btn._sync()                    # the window's fan-out after the knob
            self.assertEqual(self.paint(), self.render_of(plain))
            self.assertEqual(self.btn.accessibleName(), "")
        self.assertNotEqual(self.paint(), self.render_of(plain))

    @staticmethod
    def render_of(w):
        img = QImage(w.size(), QImage.Format.Format_ARGB32)
        img.fill(MAGENTA)
        w.render(img, flags=QWidget.RenderFlag.DrawChildren)
        return img

    def test_the_ticket_has_notches_at_both_ends(self):
        img = self.paint()
        h, w = img.height(), img.width()
        self.assertEqual(img.pixel(1, h // 2), MAGENTA)            # the left notch
        self.assertEqual(img.pixel(w - 2, h // 2), MAGENTA)        # the right notch
        self.assertNotEqual(img.pixel(2, 6), MAGENTA)              # the body above it
        self.assertNotEqual(img.pixel(w - 3, 6), MAGENTA)

    def test_accessible_name_follows_the_face(self):
        self.assertEqual(self.btn.accessibleName(), "Play")
        self.game.update(playing=True, session_start=datetime.now() - timedelta(minutes=5))
        self.btn.setText("Resume")
        self.assertEqual(self.btn.accessibleName(), "Now playing, 5 minutes")

    def test_a_label_that_is_not_play_has_no_stub(self):
        self.btn.setText("Install")
        f = self.btn.face()
        self.assertEqual((f.label, f.stub), ("Install", ''))

    def test_offers_for_the_sleeve(self):
        b = T.TicketButton("")
        self.addCleanup(b.deleteLater)
        b.set_offer('preorder', "€41.14")
        f = b.face()
        self.assertEqual((f.label, f.stub, f.role), ("Pre-order", "Lowest €41.14", 'partner'))
        self.assertEqual(b.accessibleName(), "Pre-order, lowest price €41.14")

    def anim(self):
        return self.btn.findChild(QPropertyAnimation, 'motion:stub_t')

    def tear(self):
        self.game.update(playing=True, session_start=datetime.now())
        self.btn.setText("Resume")

    def test_the_stub_tears_with_a_tween_in_full_motion(self):
        with mock.patch.object(motion_mod, 'MOTION', True), mock.patch.dict(LOOK, {'motion': 'full'}):
            self.assertEqual(self.btn.stub_t, 0.0)
            self.tear()
            self.assertIsNotNone(self.anim())
            self.assertEqual(self.anim().duration(), 220)
            self.assertEqual(self.anim().endValue(), 1.0)

    def test_reduced_motion_fades_and_off_is_instant(self):
        with mock.patch.object(motion_mod, 'MOTION', True), mock.patch.dict(LOOK, {'motion': 'reduced'}):
            self.tear()
            self.assertIsNotNone(self.anim())                  # a fade, not a move
        self.btn.reset()
        with mock.patch.object(motion_mod, 'MOTION', False):
            self.tear()
            self.assertEqual(self.btn.stub_t, 1.0)

    def test_hide_then_show_while_playing_keeps_the_stub_torn_without_replaying(self):
        with mock.patch.object(motion_mod, 'MOTION', True), mock.patch.dict(LOOK, {'motion': 'full'}):
            self.tear()
            self.btn.show()
            self.anim().stop()
            self.btn.stub_t = 1.0
            self.btn.hide()
            self.assertEqual(self.btn.stub_t, 1.0)
            self.btn.show()
            self.assertEqual(self.btn.stub_t, 1.0)
            self.assertNotEqual(self.anim().state(), QPropertyAnimation.State.Running)
            self.assertTrue(self.clock().isActive())

    def test_stub_resets_when_the_game_stops(self):
        with mock.patch.object(motion_mod, 'MOTION', False):
            self.tear()
            self.assertEqual(self.btn.stub_t, 1.0)
            self.game.update(playing=False, session_start=None)
            self.btn.setText("Play")
            self.assertEqual(self.btn.stub_t, 0.0)

    def clock(self):
        return self.btn.findChild(QTimer, 'ticketClock')

    def test_the_elapsed_clock_runs_only_while_playing_and_visible(self):
        self.assertFalse(self.clock().isActive())
        self.tear()
        self.assertFalse(self.clock().isActive())              # not visible
        self.btn.show()
        self.assertTrue(self.clock().isActive())
        self.btn.hide()
        self.assertFalse(self.clock().isActive())
        self.btn.show()
        self.game.update(playing=False)
        self.btn.setText("Play")
        self.assertFalse(self.clock().isActive())

    def test_paint_does_not_touch_state(self):
        """The face, accessible name and fitted fonts are made by state, clock and
        size changes; painting only draws."""
        self.btn.show()
        self.paint()
        with mock.patch.object(self.btn, 'setAccessibleName') as name, \
                mock.patch.object(QPushButton, 'setText') as text, \
                mock.patch.object(T, 'datetime') as dt, \
                mock.patch.object(T, 'QFontMetrics', side_effect=AssertionError('fitted')):
            self.paint()
        name.assert_not_called()
        text.assert_not_called()
        dt.now.assert_not_called()

    def test_knob_switched_after_the_game_runs_refreshes_and_stops_the_clock(self):
        self.btn.show()
        with mock.patch.dict(EVENT['knobs'], {'play_ticket': False}):
            self.tear()
            self.assertFalse(self.clock().isActive())
        self.assertEqual(self.btn.accessibleName(), "")
        self.btn._sync()                                       # what the window's fan-out does
        self.assertTrue(self.clock().isActive())
        self.assertEqual(self.btn.accessibleName(), "Now playing, 0 minutes")
        with mock.patch.dict(EVENT['knobs'], {'play_ticket': False}):
            self.btn._sync()
            self.assertFalse(self.clock().isActive())
            self.assertEqual(self.btn.accessibleName(), "")

    def test_no_clock_without_the_knob(self):
        with mock.patch.dict(EVENT['knobs'], {'play_ticket': False}):
            self.tear()
            self.btn.show()
            self.assertFalse(self.clock().isActive())

    def test_the_tick_repaints_with_the_new_minute(self):
        self.game.update(playing=True, session_start=datetime.now() - timedelta(seconds=59))
        self.btn.setText("Resume")
        before = self.btn.face().stub
        self.game['session_start'] -= timedelta(minutes=2)
        self.btn._tick()
        self.assertNotEqual(self.btn.face().stub, before)


if __name__ == '__main__':
    unittest.main()
