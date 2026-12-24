"""An event's intro (nexus/gui/intro.py): its times, where the picture goes, when
there is none, and that any press ends it and does nothing else."""

import unittest
from datetime import date
from unittest import mock

import tests.sandbox  # noqa: E402,F401  (HOME -> a temp dir; before any nexus import)

try:
    from test_gui_layout import nx
    from test_gui_ribbon import _RibbonWindow
except ImportError:             # run as tests.<module>
    from tests.test_gui_layout import nx
    from tests.test_gui_ribbon import _RibbonWindow

if nx is not None:
    from PyQt6.QtCore import QEvent, QObject, QRectF, Qt
    from PyQt6.QtGui import QImage, QKeyEvent, QPixmap
    from PyQt6.QtTest import QTest
    from PyQt6.QtWidgets import QApplication, QWidget
    from nexus import events
    from nexus.gui import event_panel, intro, motion, theme


def event(key='showtime'):
    return next(e for e in events.bundled() if e.key == key)


@unittest.skipIf(nx is None, "PyQt6 not available")
class Times(unittest.TestCase):
    def test_the_film(self):
        self.assertEqual(intro.frame_at(0), (0, 0, 1))
        self.assertEqual(intro.frame_at(intro.TITLE), (1, 0, 1))
        self.assertEqual(intro.frame_at(intro.TITLE + intro.TITLE_FADE), (1, 1, 1))
        self.assertEqual(intro.frame_at(intro.OUT + intro.OUT_FADE)[2], 0)

    def test_the_still_is_shorter(self):
        self.assertEqual(intro.frame_at(intro.STILL_TITLE + intro.TITLE_FADE, True), (1, 1, 1))
        self.assertEqual(intro.frame_at(intro.STILL_OUT + intro.OUT_FADE, True)[2], 0)

    def test_the_stage_is_never_cut_at_the_sides(self):
        for w, h in ((1600, 1000), (1920, 1080), (3440, 1440), (900, 1200), (1280, 800)):
            r = intro.picture_rect(w, h, 1600, 1000)
            self.assertAlmostEqual(r.width() / r.height(), 1.6)
            self.assertAlmostEqual(r.center().x(), w / 2)
            self.assertGreaterEqual(min(w, r.width()) / r.width(), intro.STAGE - 1e-6, (w, h))
            if w / h >= 1.6 * intro.STAGE:
                self.assertGreaterEqual(r.width(), w - 1e-6)
                self.assertGreaterEqual(r.height(), h - 1e-6)

    def test_theatres_has_no_title_and_ends_with_its_film(self):
        self.assertEqual(intro.frame_at(5000, show=intro.THEATRE)[1], 0)
        self.assertEqual(intro.frame_at(intro.THEATRE_OUT, show=intro.THEATRE), (1, 0, 1))
        self.assertEqual(intro.frame_at(5200, show=intro.THEATRE)[2], 0)

    def test_the_record_lands_on_theatres(self):
        for w, h in ((1920, 1080), (1280, 800), (3440, 1440), (900, 1200)):
            rect = intro.picture_rect(w, h, 1600, 1000)
            for place in (QRectF(700, 90, 990, 990), QRectF(200, 400, 1300, 1300)):
                self.assertEqual(intro.glide(rect, place, 0).toRect(), rect.toRect())
                got = intro.glide(rect, place, 1)
                self.assertAlmostEqual(got.height() * intro.RECORD, place.width())
                self.assertAlmostEqual(got.center().x(), place.center().x())
                self.assertAlmostEqual(got.center().y(), place.center().y())

    def test_the_second_line(self):
        self.assertEqual(intro.second_line(event()), "Stranger Than Heaven  ·  15 January")

    def test_the_grain_is_fine_and_faint(self):
        img = intro.grain().toImage()
        alphas = {img.pixelColor(x, y).alpha() for x in range(0, 256, 5) for y in range(0, 256, 5)}
        self.assertLessEqual(max(alphas), 6)
        self.assertGreater(len(alphas), 3)


@unittest.skipIf(nx is None, "PyQt6 not available")
class Allowed(unittest.TestCase):
    def test_which_events_have_one(self):
        self.assertTrue(intro.has_intro(event()))
        self.assertFalse(intro.has_intro(event('festive')))
        self.assertFalse(intro.has_intro(None))

    def test_motion_off_and_high_contrast_have_none(self):
        for level, contrast, want in (('full', False, True), ('reduced', False, True),
                                      ('off', False, False), ('full', True, False)):
            with mock.patch.object(motion, 'level', return_value=level), \
                    mock.patch.dict(theme.LOOK, contrast=contrast):
                self.assertEqual(intro.allowed(), want, (level, contrast))


@unittest.skipIf(nx is None, "PyQt6 not available")
class Window(_RibbonWindow):
    def setUp(self):
        super().setUp()
        self.level = 'reduced'                  # the still: no media player in the tests
        p = mock.patch.object(motion, 'level', side_effect=lambda: self.level)
        p.start()
        self.addCleanup(p.stop)
        self.addCleanup(lambda: self.win.intro and self.win.intro.stop())
        self.win._apply_controls({'theatre_layout': 'tabs'})

    def play(self):
        self.win.play_intro(event())
        QApplication.processEvents()
        return self.win.intro

    def test_it_covers_the_window_and_goes_when_over(self):
        over = self.play()
        self.assertTrue(over.isVisible())
        self.assertEqual(over.geometry(), self.win.background.rect())
        self.assertTrue(over.still)
        with mock.patch.object(intro, 'frame_at', return_value=(1, 1, 0)):
            over._tick()
        self.assertIsNone(self.win.intro)

    def test_a_key_ends_it_and_does_nothing_else(self):
        w = self.win
        over = self.play()
        theatre = w._theatre
        QTest.keyClick(w, Qt.Key.Key_F11)
        self.assertIsNotNone(over._skip_from)
        self.assertEqual(w._theatre, theatre)

    def test_a_modifier_alone_does_not_end_it(self):
        over = self.play()
        QApplication.sendEvent(self.win, QKeyEvent(
            QEvent.Type.KeyPress, Qt.Key.Key_Shift, Qt.KeyboardModifier.NoModifier))
        self.assertIsNone(over._skip_from)

    def test_a_click_ends_it(self):
        over = self.play()
        QTest.mouseClick(over, Qt.MouseButton.LeftButton)
        self.assertIsNotNone(over._skip_from)

    def test_a_pad_button_ends_it_and_does_nothing_else(self):
        w = self.win
        over = self.play()
        with mock.patch.object(w, '_open_modal', side_effect=AssertionError('went on')):
            w._pad_action('accept')
        self.assertIsNotNone(over._skip_from)

    def test_never_two_and_never_over_a_game(self):
        self.assertIsNotNone(self.play())
        self.assertIsNone(self.win.cover_intro(event()))
        self.win.intro.stop()
        with mock.patch('nexus.gui.window.now_playing', return_value={'slug': 'x'}):
            self.assertIsNone(self.win.cover_intro(event()))

    def test_none_with_motion_off_or_without_files(self):
        self.assertIsNone(self.win.cover_intro(event('festive')))
        self.level = 'off'
        self.assertIsNone(self.win.cover_intro(event()))

    def test_a_film_that_does_not_start_gives_the_still(self):
        self.level = 'full'
        with mock.patch.object(intro.IntroOverlay, '_start_film', return_value=False):
            over = self.play()
        self.assertTrue(over.still)
        self.assertFalse(over._image.isNull())

    def test_a_film_with_no_picture_yet_gives_the_still(self):
        self.level = 'full'
        with mock.patch.object(intro.IntroOverlay, '_start_film', return_value=True):
            over = self.play()
        self.assertFalse(over.still)
        over._film_late()
        self.assertTrue(over.still)

    def test_the_focus_ring_waits_under_it(self):
        ring = self.win.focus_ring
        ring.resize(300, 200)
        ring._rect, ring._clip = QRectF(20, 20, 100, 60), QRectF(0, 0, 300, 200)

        def drawn():
            img = QImage(300, 200, QImage.Format.Format_ARGB32_Premultiplied)
            img.fill(0)
            ring.render(img, flags=QWidget.RenderFlag(0))
            return img.pixelColor(70, 20).alpha() > 0
        self.assertTrue(drawn())
        self.play()
        self.assertFalse(drawn())
        self.win.intro.stop()
        self.assertTrue(drawn())

    def test_it_stays_on_top(self):
        over = self.play()
        late = QWidget(self.win.background)
        over._tick()
        self.assertIs(self.win.background.children()[-1], over)


@unittest.skipIf(nx is None, "PyQt6 not available")
class Theatre(_RibbonWindow):
    """Theatre's own film, the first time it opens."""

    def setUp(self):
        super().setUp()
        w = self.win
        self.level = 'full'
        for p in (mock.patch.object(motion, 'level', side_effect=lambda: self.level),
                  mock.patch.object(intro.IntroOverlay, '_start_film', return_value=True),
                  mock.patch.dict(theme.EVENT, key='showtime', knobs={
                      **theme.EVENT['knobs'], 'theatre_intro': True, 'theatre_bg': 'record'}),
                  mock.patch.object(w, '_events_cat', (event(),)),
                  mock.patch.object(intro, 'files', side_effect=lambda key, show=intro.OPENING:
                                    ('film', None))):
            p.start()
            self.addCleanup(p.stop)
        w._theatre_intros.clear()
        self.addCleanup(lambda: w.intro and w.intro.stop())
        w.set_theatre(False)

    def test_once_and_over_the_window(self):
        w = self.win
        w.set_theatre(True)
        self.assertIs(w.intro.kind, intro.THEATRE)
        self.assertTrue(w.intro.isVisible())
        w.intro.stop()
        w.set_theatre(False)
        w.set_theatre(True)
        self.assertIsNone(w.intro)

    def test_the_knob_off_or_another_look(self):
        w = self.win
        theme.EVENT['knobs']['theatre_intro'] = False
        w.set_theatre(True)
        self.assertIsNone(w.intro)
        w.set_theatre(False)
        theme.EVENT['knobs']['theatre_intro'] = True
        theme.EVENT['key'] = None
        w.set_theatre(True)
        self.assertIsNone(w.intro)

    def test_reduced_motion_just_opens(self):
        self.level = 'reduced'
        self.win.set_theatre(True)
        self.assertIsNone(self.win.intro)

    def test_no_picture_from_the_film_ends_it(self):
        self.win.set_theatre(True)
        self.win.intro._film_late()
        self.assertIsNone(self.win.intro)

    def test_the_pictures_edge_does_not_show_while_it_fades(self):
        w = self.win
        w.set_theatre(True)
        over = w.intro
        over._image = QImage(160, 100, QImage.Format.Format_RGB32)
        over._image.fill(over.dark)
        over.record = lambda: QRectF(500, 100, 300, 300).toRect()
        over.resize(900, 600)
        with mock.patch.object(over, 'opacities', return_value=(1, 0, 0.5)), \
                mock.patch.object(over, '_glided', return_value=1.0), \
                mock.patch.object(intro, 'grain', return_value=QPixmap()):
            img = QImage(900, 600, QImage.Format.Format_RGB32)
            img.fill(Qt.GlobalColor.white)
            over.render(img, flags=QWidget.RenderFlag(0))
        self.assertEqual(img.pixelColor(650, 250), img.pixelColor(5, 5))     # in it, beside it
        self.assertGreater(img.pixelColor(5, 5).lightness(), 80)

    def test_leaving_theatre_ends_it(self):
        self.win.set_theatre(True)
        self.win.set_theatre(False)
        self.assertIsNone(self.win.intro)

    def test_the_place_is_the_backdrops(self):
        w = self.win
        w.set_theatre(True)
        w._sync_record()
        for layout in ('tabs', 'ribbon'):
            w._apply_controls({'theatre_layout': layout})
            with mock.patch.object(w.background, 'set_record') as shown, \
                    mock.patch('nexus.gui.widgets.in_thread',
                               side_effect=lambda work, done: done(QImage(4, 4, QImage.Format.Format_ARGB32), None)):
                w._record._lru.clear()
                w._record_show(None)
            self.assertEqual(w.record_place(), shown.call_args[0][1], layout)
        w.set_theatre(False)
        self.assertIsNone(w.record_place())


@unittest.skipIf(nx is None, "PyQt6 not available")
class Music(_RibbonWindow):
    """When the film's music starts and ends; no audio is ever opened."""
    def setUp(self):
        super().setUp()
        self.did = []

        class Fake(QObject):
            def __getattr__(me, name):
                if name in ('play', 'fade', 'stop'):
                    return lambda: self.did.append(name)
                raise AttributeError(name)
        self.asked = []
        from nexus.gui.sounds import FilmMusic
        self.real_load = FilmMusic.load

        def load(parent, path):
            self.asked.append(path.name)
            return Fake(parent)
        self.level = 'full'
        for p in (mock.patch.object(motion, 'level', side_effect=lambda: self.level),
                  mock.patch.object(intro.IntroOverlay, '_start_film', return_value=True),
                  mock.patch('nexus.gui.window.FilmMusic.load', side_effect=load)):
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(lambda: self.win.intro and self.win.intro.stop())

    def play(self, on=True):
        self.win.prefs.events = {**self.win.prefs.events, 'by_key': {
            'showtime': {'offered': None, 'tried': True, 'knobs': {'sounds': on}}}}
        self.win.play_intro(event())
        return self.win.intro

    def film(self, over):
        over._image = QImage(16, 10, QImage.Format.Format_RGB32)
        over._begin()

    def test_it_starts_with_the_film_and_rings_on_after_it(self):
        over = self.play()
        self.assertEqual((self.asked, self.did), (['intro.opus'], []))
        self.film(over)
        self.assertEqual(self.did, ['play'])
        with mock.patch.object(intro, 'frame_at', return_value=(1, 1, 0)):
            over._tick()
        self.assertIsNone(self.win.intro)
        self.assertEqual(self.did, ['play'])

    def test_a_press_fades_it_and_the_window_going_stops_it(self):
        over = self.play()
        self.film(over)
        over.skip()
        self.assertEqual(self.did, ['play', 'fade'])
        over.stop()
        self.assertEqual(self.did[-1], 'stop')

    def test_only_with_the_events_sounds_on_and_full_motion(self):
        self.play(on=False)
        self.assertEqual(self.asked, [])
        self.win.intro.stop()
        self.level = 'reduced'
        self.play()
        self.assertEqual((self.asked, self.did), ([], []))

    def test_a_film_that_never_comes_has_no_music(self):
        over = self.play()
        over._film_late()                                         # the still instead
        self.assertEqual(self.did, ['stop'])

    def test_nothing_is_opened_with_sound_off_for_the_process(self):
        from pathlib import Path
        with mock.patch('nexus.gui.sounds._audio_outputs', side_effect=AssertionError('asked')):
            self.assertIsNone(self.real_load(self.win, Path(__file__)))

    def test_the_files_are_there_and_small(self):
        for show in (intro.OPENING, intro.THEATRE):
            self.assertLess(intro.music_file('showtime', show).stat().st_size, 250_000)


@unittest.skipIf(nx is None, "PyQt6 not available")
class Replay(unittest.TestCase):
    def test_the_button_shows_while_the_event_is_used(self):
        page = event_panel.EventPage()
        self.addCleanup(page.deleteLater)
        got = []
        page.act.connect(lambda *a: got.append(a))
        with mock.patch.object(motion, 'level', return_value='full'):
            for key, using, want in (('showtime', True, True), ('showtime', False, False),
                                     ('festive', True, False)):
                ev = event(key)
                page.load(ev, events.resolve_knobs(ev, {}), 'now', using, True)
                self.assertEqual(not page.btn_intro.isHidden(), want, (key, using))
        page.load(event(), events.resolve_knobs(event(), {}), 'now', True, True)
        page.btn_intro.click()
        self.assertEqual(got, [('showtime', 'intro')])


class Today(unittest.TestCase):
    def test_another_day_only_in_a_profile_copy(self):
        from nexus.platform import profile
        with mock.patch.dict('os.environ', NEXUS_TODAY='2027-01-08'):
            with mock.patch.object(profile, 'PROFILE', 'dev'):
                self.assertEqual(profile.today(), date(2027, 1, 8))
            with mock.patch.object(profile, 'PROFILE', ''):
                self.assertIsNone(profile.other_day())
        with mock.patch.dict('os.environ', NEXUS_TODAY='soon'), \
                mock.patch.object(profile, 'PROFILE', 'dev'):
            self.assertIsNone(profile.other_day())


if __name__ == '__main__':
    unittest.main()
