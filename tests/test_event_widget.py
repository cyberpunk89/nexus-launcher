"""w-224: the event Home widget engine (layouts), the record sleeve's pure
helpers (state, record, price) and the sleeve on Home. Every date is injected."""

import os
import unittest
from pathlib import Path
from datetime import date
from types import SimpleNamespace
from unittest import mock

import tests.sandbox  # noqa: E402,F401  (HOME -> a temp dir; before any nexus import)

try:
    from test_gui_layout import nx
except ImportError:             # run as tests.<module>
    from tests.test_gui_layout import nx

if nx is not None:
    from PyQt6.QtCore import Qt
    from PyQt6.QtWidgets import QLabel
    from nexus import events
    from nexus.gui import advent as A
    from nexus.gui import dashboard as D
    from nexus.gui import event_widget as EW
    from nexus.gui.theme import EVENT
    from nexus.gui.widget_spec import SPEC

FIXTURE = os.path.join(os.path.dirname(__file__), 'fixtures', 'events')


class Case(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if nx is None:
            raise unittest.SkipTest("PyQt6 not available")


class Registry(Case):
    def test_layouts_are_registered_by_key(self):
        self.assertIn('advent', EW.LAYOUTS)
        self.assertTrue(issubclass(EW.LAYOUTS['advent'], EW.Layout))

    def test_saved_advent_kind_loads(self):
        """A saved Home with kind `advent` still builds the Advent widget, which
        is the event widget with the advent layout pinned."""
        self.assertIn('advent', D.DASH_WIDGETS)
        cls = D.DASH_WIDGETS['advent']
        self.assertIs(cls, A.AdventWidget)
        self.assertTrue(issubclass(cls, EW.EventWidget))
        self.assertEqual((cls.KIND, cls.LAYOUT), ('advent', 'advent'))
        saved = [{'id': 'advent', 'size': 'wide', 'hidden': False}]
        out = D.dash_normalize(saved)
        item = next(i for i in out if i['id'] == 'advent')
        self.assertEqual((item['size'], item['hidden']), ('wide', False))

    def test_the_event_kind_is_a_widget_of_its_own(self):
        self.assertIn('event', D.DASH_WIDGETS)
        self.assertTrue(issubclass(D.DASH_WIDGETS['event'], EW.EventWidget))
        self.assertIsNone(D.DASH_WIDGETS['event'].LAYOUT)

    def test_the_knob_picks_the_layout(self):
        w = D.DASH_WIDGETS['event']()
        self.addCleanup(w.deleteLater)
        for knob, key in (('advent', 'advent'), ('countdown', 'sleeve'), ('none', None)):
            with mock.patch.dict(EVENT['knobs'], {'home_widget': knob}):
                self.assertEqual(w.layout_key(None), key, knob)

    def test_no_layout_no_content(self):
        w = D.DASH_WIDGETS['event']()
        self.addCleanup(w.deleteLater)
        with mock.patch.dict(EVENT['knobs'], {'home_widget': 'none'}):
            self.assertFalse(w.has_content(SimpleNamespace()))


class Sleeve(Case):
    def test_state_is_countdown_before_the_day_out_from_it_and_owned_beats_both(self):
        rel = date(2027, 2, 12)
        self.assertEqual(EW.sleeve_state(rel, date(2027, 2, 1), False), 'countdown')
        self.assertEqual(EW.sleeve_state(rel, date(2027, 2, 11), False), 'countdown')
        self.assertEqual(EW.sleeve_state(rel, rel, False), 'out')
        self.assertEqual(EW.sleeve_state(rel, date(2027, 3, 1), False), 'out')
        self.assertEqual(EW.sleeve_state(rel, date(2027, 2, 1), True), 'owned')
        self.assertEqual(EW.sleeve_state(rel, date(2027, 3, 1), True), 'owned')

    def test_no_release_day_means_it_is_out(self):
        self.assertEqual(EW.sleeve_state(None, date(2027, 2, 1), False), 'out')

    def test_the_record_slides_out_as_the_day_comes(self):
        self.assertEqual(EW.record_out(0), 1.0)
        self.assertEqual(EW.record_out(-5), 1.0)
        self.assertEqual(EW.record_out(None), 1.0)
        self.assertEqual(EW.record_out(30), 0.15)
        self.assertEqual(EW.record_out(400), 0.15)
        steps = [EW.record_out(d) for d in (30, 20, 10, 3, 1, 0)]
        self.assertEqual(steps, sorted(steps))
        self.assertTrue(0.15 < EW.record_out(15) < 1.0)

    def test_countdown_words(self):
        rel = date(2027, 2, 12)
        self.assertEqual(EW.countdown_text(rel, date(2027, 1, 31)), "12 days to go")
        self.assertEqual(EW.countdown_text(rel, date(2027, 2, 11)), "Tomorrow")
        self.assertEqual(EW.countdown_text(rel, rel), "Out today")
        self.assertEqual(EW.countdown_text(rel, date(2027, 2, 20)), "Out now")
        self.assertEqual(EW.countdown_text(None, rel), "Out now")


class Price(Case):
    SUMMARY = {
        'wishlist': [{'appid': 424242, 'title': 'Neon Night Revue',
                      'price': {'currentStr': '€59.99', 'best': {'priceStr': '€41.14',
                                                                'seller': 'keyshop'}}}],
        'library': [{'appid': 7, 'title': 'Other', 'price': {'currentStr': '€9.99'}}],
        'upcoming': [{'appid': 99, 'title': 'Not mine', 'price': {'currentStr': '€1.00'}}],
    }

    def test_lowest_price_of_a_wishlist_game(self):
        self.assertEqual(EW.event_price(self.SUMMARY, 424242), "€41.14")

    def test_a_library_game_and_a_string_appid(self):
        self.assertEqual(EW.event_price(self.SUMMARY, '7'), "€9.99")

    def test_only_wishlist_and_library_count(self):
        self.assertIsNone(EW.event_price(self.SUMMARY, 99))

    def test_no_price_unknown_game_no_summary_or_no_appid(self):
        s = {'wishlist': [{'appid': 5, 'price': None}, {'appid': 6, 'price': {}}]}
        self.assertIsNone(EW.event_price(s, 5))
        self.assertIsNone(EW.event_price(s, 6))
        self.assertIsNone(EW.event_price(s, 12345))
        self.assertIsNone(EW.event_price(None, 424242))
        self.assertIsNone(EW.event_price({}, 424242))
        self.assertIsNone(EW.event_price(self.SUMMARY, None))
        self.assertIsNone(EW.event_price({'wishlist': 'junk', 'library': [None, 3]}, 1))


class Hub:
    """What the sleeve reads from the window: the catalogue, the day, the cached
    Deals summary, the library."""

    def __init__(self, today=date(2027, 1, 31), games=(), summary=None, gamedb=True):
        self._events_cat = events.catalogue(FIXTURE)
        self.dashboard = SimpleNamespace(feed=SimpleNamespace(data={'today': today.isoformat()}))
        self.config = {'gamedb_enabled': gamedb}
        self.opened = []
        self.dealspage = SimpleNamespace(_data=lambda: summary or {},
                                         _open=lambda url: self.opened.append(url))
        self._games = list(games)
        self.actions, self.pages = [], []
        self.on_game_action = lambda a, g: self.actions.append((a, g['slug']))
        self._open_on_play = lambda g: self.pages.append(g['slug'])
        self._tile_clicked = lambda g, m: self.pages.append(g['slug'])

    def _smart_facts(self):
        return {}


SUMMARY = {'wishlist': [{'appid': 424242, 'title': 'Neon Night Revue',
                         'price': {'currentStr': '€59.99', 'best': {'priceStr': '€41.14'}}}]}


class OnHome(Case):
    def setUp(self):
        for patch in (mock.patch.dict(EVENT, {'key': 'showtime-test'}),
                      mock.patch.dict(EVENT['knobs'], {'home_widget': 'countdown',
                                                       'play_ticket': True}),
                      mock.patch.object(nx.gamedb if hasattr(nx, 'gamedb') else EW.gamedb,
                                        'summary', side_effect=AssertionError("network"))):
            patch.start()
            self.addCleanup(patch.stop)

    def make(self, hub, size='small'):
        w = D.DASH_WIDGETS['event']()
        self.addCleanup(w.deleteLater)
        w.size_, w.options = size, {}
        w.bind(hub)
        w.fill(hub)
        return w

    @staticmethod
    def texts(w):
        return [lab.text() for lab in w.findChildren(QLabel) if not lab.isHidden()]

    @staticmethod
    def cta(w):
        from nexus.gui.ticket import TicketButton
        return next(b for b in w.findChildren(TicketButton) if not b.isHidden())

    def test_the_sleeve_layout_is_registered(self):
        self.assertIn('sleeve', EW.LAYOUTS)
        self.assertTrue(issubclass(EW.LAYOUTS['sleeve'], EW.Layout))

    def test_the_spec_is_a_hidden_small_and_wide_widget_off_every_default_home(self):
        from nexus.gui.layouts import dash_preset, PRESET_LABELS
        spec = SPEC['event']
        self.assertTrue(spec.hidden)
        self.assertEqual((spec.sizes, spec.default), (('small', 'wide'), 'small'))
        for key in PRESET_LABELS:
            self.assertNotIn('event', [i['id'] for i in dash_preset(key) if not i['hidden']], key)

    def test_before_the_day_it_counts_down_and_offers_a_pre_order(self):
        hub = Hub(summary=SUMMARY)
        w = self.make(hub)
        t = self.texts(w)
        self.assertIn("Upcoming show", t)
        self.assertIn("Neon Night Revue", t)
        self.assertIn("12 days to go", t)
        f = self.cta(w).face()
        self.assertEqual((f.label, f.stub, f.role), ("Pre-order", "Lowest €41.14", 'partner'))
        self.assertTrue(w.has_content(hub))

    def test_the_title_is_plain_text(self):
        import dataclasses
        hub = Hub(summary=SUMMARY)
        hub._events_cat = [dataclasses.replace(hub._events_cat[0], game="<b>Bold</b> & <i>x</i>")]
        w = self.make(hub)
        lab = next(lab for lab in w.findChildren(QLabel) if "Bold" in lab.text())
        self.assertEqual(lab.text(), "<b>Bold</b> & <i>x</i>")
        self.assertEqual(lab.textFormat(), Qt.TextFormat.PlainText)

    def test_the_title_is_in_the_ui_face_not_the_event_face(self):
        # w-238 review: a game's title is never set in the event's display face.
        from nexus.gui.theme import FONTS
        with mock.patch.object(FONTS, 'display', 'Lexend'):
            w = self.make(Hub(summary=SUMMARY))
            lab = next(lab for lab in w.findChildren(QLabel) if lab.text() == "Neon Night Revue")
            self.assertNotEqual(lab.font().family(), 'Lexend')

    def test_on_the_day_it_is_buy_now(self):
        w = self.make(Hub(date(2027, 2, 12), summary=SUMMARY))
        self.assertIn("Out today", self.texts(w))
        f = self.cta(w).face()
        self.assertEqual((f.label, f.role), ("Buy now", 'accent'))

    def test_no_price_no_stub(self):
        w = self.make(Hub(summary={}))
        self.assertEqual(self.cta(w).face().stub, '')
        w = self.make(Hub(gamedb=False, summary=SUMMARY))          # Game-db off: no price either
        self.assertEqual(self.cta(w).face().stub, '')

    def test_owned_it_is_play(self):
        g = {'slug': 'neon', 'display_name': 'Neon Night Revue', 'appid': 424242,
             'launcher': '/neon'}
        hub = Hub(games=[g], summary=SUMMARY)
        w = self.make(hub)
        self.assertIn("Now showing", self.texts(w))
        b = self.cta(w)
        self.assertEqual(b.text(), "Play")
        b.click()
        self.assertEqual(hub.actions, [('launch', 'neon')])

    def test_pre_order_opens_the_store_page(self):
        hub = Hub(summary=SUMMARY)
        self.cta(self.make(hub)).click()
        self.assertEqual(len(hub.opened), 1)
        self.assertIn('424242', hub.opened[0])

    def test_no_store_page_no_click(self):
        import dataclasses
        hub = Hub(summary=SUMMARY)
        hub._events_cat = [dataclasses.replace(hub._events_cat[0], appid=None)]
        b = self.cta(self.make(hub))
        self.assertFalse(b.isEnabled())
        self.assertTrue(self.cta(self.make(Hub(summary=SUMMARY))).isEnabled())

    def test_the_record_is_as_far_out_as_the_days_say(self):
        from nexus.gui.event_widget import RecordSleeve
        w = self.make(Hub(summary=SUMMARY))
        self.assertAlmostEqual(w.findChild(RecordSleeve).out, EW.record_out(12))
        w = self.make(Hub(date(2027, 2, 12), summary=SUMMARY))
        self.assertEqual(w.findChild(RecordSleeve).out, 1.0)

    def test_small_and_wide_both_build(self):
        for size in ('small', 'wide'):
            w = self.make(Hub(summary=SUMMARY), size)
            self.assertIn("Neon Night Revue", self.texts(w), size)
            self.assertEqual(self.cta(w).face().label, "Pre-order", size)

    def test_it_leaves_home_without_an_event_a_game_or_the_knob(self):
        hub = Hub(summary=SUMMARY)
        w = self.make(hub)
        with mock.patch.dict(EVENT, {'key': None}):
            self.assertFalse(w.has_content(hub))
        with mock.patch.dict(EVENT['knobs'], {'home_widget': 'none'}):
            self.assertFalse(w.has_content(hub))
        import dataclasses
        hub._events_cat = [dataclasses.replace(hub._events_cat[0], game=None)]
        self.assertFalse(w.has_content(hub))

    def test_the_cached_summary_is_all_it_reads(self):
        """A rebuild at another day re-reads the cache, never the network (the
        summary() call is patched to fail in setUp)."""
        hub = Hub(summary=SUMMARY)
        w = self.make(hub)
        hub.dashboard.feed.data = {'today': '2027-02-05'}
        w.fill(hub)
        self.assertIn("7 days to go", self.texts(w))


class Player(Case):
    """widget_art 'player' (w-283): the rendered record player."""
    make, texts, cta = OnHome.make, staticmethod(OnHome.texts), staticmethod(OnHome.cta)

    def setUp(self):
        if not EW.RecordPlayer.ready('showtime'):
            self.skipTest("Qt here can't read WebP")
        OnHome.setUp(self)
        for patch in (mock.patch.dict(EVENT, {'key': 'showtime'}),
                      mock.patch.dict(EVENT['knobs'], {'widget_art': 'player'})):
            patch.start()
            self.addCleanup(patch.stop)

    def hub(self, **kw):
        import dataclasses
        hub = Hub(summary=SUMMARY, **kw)
        hub._events_cat = [dataclasses.replace(hub._events_cat[0], key='showtime')]
        return hub

    def art(self, w):
        return w.findChild(EW.RecordPlayer)

    def test_the_words_and_button_are_the_countdowns(self):
        for size in ('small', 'wide'):
            w = self.make(self.hub(), size)
            self.assertIsNotNone(self.art(w), size)
            self.assertIn("12" if size == 'wide' else "12 days to go", self.texts(w))
            self.assertEqual(self.cta(w).face().label, "Pre-order")

    def test_the_days_are_a_big_number_on_the_wide_card(self):
        w = self.make(self.hub(), 'wide')
        big = w.findChild(QLabel, "ShowDays")
        self.assertEqual(big.text(), "12")
        self.assertIn("days to go", self.texts(w))
        self.assertEqual(big.parentWidget().accessibleName(), "12 days to go")
        self.assertIsNone(self.make(self.hub(), 'small').findChild(QLabel, "ShowDays"))

    def test_the_sleeve_stands_beside_it_only_on_a_wide_card(self):
        self.assertGreater(self.art(self.make(self.hub(), 'wide'))._sw, 0)
        self.assertEqual(self.art(self.make(self.hub(), 'small'))._sw, 0)

    def test_the_sleeves_sun_rises_day_by_day(self):
        self.assertEqual([EW.sleeve_picture('showtime', d) for d in (40, 7, 1, 0, -3, None)],
                         ['record-sleeve-7', 'record-sleeve-7', 'record-sleeve-1',
                          'record-sleeve', 'record-sleeve', 'record-sleeve'])
        self.assertEqual(EW.sleeve_picture('vespers', 5), 'record-sleeve')     # none of its own
        self.assertEqual(self.art(self.make(self.hub(), 'wide')).cover, 'record-sleeve-7')

    def test_tonights_stop_on_the_card(self):
        import dataclasses
        hub = self.hub()
        stops = tuple({'place': p, 'year': 1900 + i} for i, p in enumerate(("Ona", "Twill")))
        ev = dataclasses.replace(hub._events_cat[0], stops=stops, start=date(2027, 1, 30),
                                 end=date(2027, 2, 2))
        w = self.make(hub)
        self.assertIsNone(w.findChild(EW.TourLine))
        before = w.signature(hub)
        with mock.patch.dict(EVENT, {'tour': ev}):
            self.assertNotEqual(w.signature(hub), before)
            w = self.make(hub)
            line = w.findChild(EW.TourLine)
            self.assertEqual((line.at, line.accessibleName()), (0, "Tonight: Ona, 1900"))
            line.grab()
            hub.dashboard.feed.data = {'today': '2027-02-01'}
            w = self.make(hub)
            self.assertIn("Tonight: Twill, 1901", self.texts(w))
            hub.dashboard.feed.data = {'today': '2027-02-03'}           # the event is over
            self.assertIsNone(self.make(hub).findChild(EW.TourLine))

    def test_the_tour_fills_the_middle_of_a_wide_card(self):
        import dataclasses
        hub = self.hub()
        stops = tuple({'place': p, 'year': 1900 + i} for i, p in enumerate(("Ona", "Twill")))
        ev = dataclasses.replace(hub._events_cat[0], stops=stops, start=date(2027, 1, 1),
                                 end=date(2027, 2, 2))
        self.assertIsNone(self.make(self.hub(), 'wide').findChild(EW.TourList))     # no tour
        with mock.patch.dict(EVENT, {'tour': ev}):
            w = self.make(hub, 'wide')
            stage, tour, line = (w.findChild(c) for c in (EW.ShowStage, EW.TourList, EW.TourLine))
            for width, in_the_middle in ((EW.ShowStage.TOUR_FROM + 40, True), (560, False)):
                stage.resize(EW.scaled(width), 170)
                stage._fit()                                      # hidden: no resize event
                self.assertEqual((not tour.isHidden(), not line.isHidden()),
                                 (in_the_middle, not in_the_middle), width)
            w.grab()                                              # the arcs and the list paint
            self.assertIsNone(self.make(hub, 'small').findChild(EW.TourList))

    def test_without_the_pictures_it_is_the_drawn_sleeve(self):
        with mock.patch.object(EW.RecordPlayer, 'ready', staticmethod(lambda _e: False)):
            w = self.make(self.hub())
        self.assertIsNone(self.art(w))
        self.assertIsNotNone(w.findChild(EW.RecordSleeve))

    def test_high_contrast_and_glow_off_draw_the_sleeve(self):
        from nexus.gui.theme import LOOK
        for look in ({'contrast': True}, {'glow': 0}):
            with mock.patch.dict(LOOK, look):
                hub = self.hub()
                w = self.make(hub)
                self.assertIsNone(self.art(w), look)
                plain = w.signature(hub)
            self.assertNotEqual(plain, w.signature(hub))          # so the card is drawn again

    def test_it_turns_only_while_wanted_and_runs_down(self):
        a = self.art(self.make(self.hub()))
        self.assertFalse(a._timer.isActive())
        a._timer.start()
        for _ in range(40):
            a.advance(0.05, True)
        self.assertEqual(a.speed, 1.0)
        self.assertGreater(a.angle, 0)
        for _ in range(40):
            a.advance(0.05, False)
        self.assertEqual(a.speed, 0.0)
        self.assertFalse(a._timer.isActive())
        at = a.angle
        a.advance(0.05, False)
        self.assertEqual(a.angle, at)

    def test_the_pointer_on_the_card_starts_it_at_full_motion_only(self):
        from PyQt6.QtCore import QEvent
        from nexus.gui import motion
        for level, runs in (('full', True), ('reduced', False), ('off', False)):
            w = self.make(self.hub())
            with mock.patch.object(motion, 'level', return_value=level):
                self.art(w).eventFilter(w, QEvent(QEvent.Type.Enter))
            self.assertEqual(self.art(w)._timer.isActive(), runs, level)
            self.art(w)._timer.stop()

    def test_it_wants_to_turn_only_under_the_pointer(self):
        from nexus.gui import motion
        w = self.make(self.hub())
        w.show()
        for under in (True, False):
            w.setAttribute(Qt.WidgetAttribute.WA_UnderMouse, under)
            with mock.patch.object(motion, 'level', return_value='full'):
                self.assertEqual(self.art(w)._wanted(), under)
        w.hide()

    def test_leaving_home_stops_the_motor(self):
        w = self.make(self.hub())
        w.show()
        a = self.art(w)
        a._timer.start()
        a.speed = 1.0
        w.hide()
        self.assertFalse(a._timer.isActive())
        self.assertEqual(a.speed, 0.0)

    def test_turning_repaints_the_label(self):
        a = self.art(self.make(self.hub(), 'wide'))
        before = a.grab().toImage()
        a.angle = 90.0
        self.assertNotEqual(before, a.grab().toImage())


class Pictures(unittest.TestCase):
    def test_an_events_pictures_stay_under_a_megabyte(self):
        root = Path(__file__).resolve().parents[1] / 'assets' / 'events'
        for folder in root.iterdir():
            files = [f for f in folder.rglob('*') if f.is_file()]
            size = sum(f.stat().st_size for f in files if f.suffix != '.webm')
            self.assertLess(size, 1_000_000, folder.name)
            film = sum(f.stat().st_size for f in files if f.suffix == '.webm')
            self.assertLess(film, 3_500_000, folder.name)      # the intro and Theatre's

    def test_a_missing_picture_is_none(self):
        from nexus.gui import effects
        self.assertIsNone(effects.art_image('nope', 'nothing', 100))
        self.assertIsNone(effects.art_place('nope', 'nothing'))
