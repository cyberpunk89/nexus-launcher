"""Seasons (w-176): the date table with its year wrap, the saved `season`
block, the offer once per season and the restore only when the look is
unchanged. Dates are always passed in: nothing here reads the clock."""

import os
import tempfile
import dataclasses
import unittest
from datetime import date
from pathlib import Path

import tests.sandbox  # noqa: E402,F401  (HOME -> a temp dir; before any nexus import)

try:
    from test_gui_layout import nx, flush_deletes
except ImportError:             # run as tests.<module>
    from tests.test_gui_layout import nx, flush_deletes
from tests.patching import set_gui  # noqa: E402

from nexus import events as events_mod  # noqa: E402
from nexus.gui import seasons  # noqa: E402
from nexus.gui.theme import APPEARANCE_DEFAULT, normalize_appearance, PRESETS  # noqa: E402

FESTIVE = seasons.season_look(seasons.SEASONS[0])
OWN = seasons.look_part(normalize_appearance({}))      # the default Rose Pine look
EMPTY = seasons.clean_season(None)
FEST = seasons.SEASONS[:1]       # Festive alone: Showtime (w-199) ships next to it


class Table(unittest.TestCase):
    def test_window_spans_the_new_year(self):
        for d, inside in ((date(2026, 11, 30), False), (date(2026, 12, 1), True),
                          (date(2026, 12, 31), True), (date(2027, 1, 1), True),
                          (date(2027, 1, 6), True), (date(2027, 1, 7), False),
                          (date(2027, 7, 1), False)):
            self.assertEqual(seasons.current(d, FEST) is not None, inside, d)

    def test_key_is_the_year_it_starts_in(self):
        s = seasons.SEASONS[0]
        self.assertEqual(seasons.season_key(s, date(2026, 12, 1)), 2026)
        self.assertEqual(seasons.season_key(s, date(2026, 12, 31)), 2026)
        self.assertEqual(seasons.season_key(s, date(2027, 1, 3)), 2026)
        self.assertEqual(seasons.season_key(s, date(2027, 1, 6)), 2026)
        self.assertEqual(seasons.season_key(s, date(2027, 12, 1)), 2027)

    def test_the_look_is_a_real_preset(self):
        self.assertIn(seasons.SEASONS[0].look, PRESETS)
        self.assertTrue(FESTIVE['snow'])


class Block(unittest.TestCase):
    def test_old_and_junk_blocks_are_empty(self):
        for raw in (None, 'x', 5, [], {}, {'offered': 'soon', 'restore': 3},
                    {'offered': True}):
            self.assertEqual(seasons.clean_season(raw),
                             {'offered': None, 'restore': None, 'applied': None}, raw)

    def test_a_restore_needs_its_applied_look(self):
        self.assertIsNone(seasons.clean_season({'restore': OWN})['restore'])
        got = seasons.clean_season({'offered': 2026, 'restore': OWN, 'applied': FESTIVE})
        self.assertEqual(got, {'offered': 2026, 'restore': OWN, 'applied': FESTIVE})

    def test_bad_values_in_a_look_fall_back_to_defaults(self):
        got = seasons.clean_season({'restore': {'theme': 'nope', 'snow': 'yes'},
                                    'applied': FESTIVE})
        self.assertEqual(got['restore'], OWN)

    def test_prefs_load_without_a_season_and_round_trip_it(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / 'library.json'
            path.write_text('{"view": "home"}')
            prefs = nx.LibraryPrefs.__new__(nx.LibraryPrefs)
            prefs.PATH = path
            prefs.__init__()
            self.assertEqual(prefs.season, EMPTY)
            prefs.season = {'offered': 2026, 'restore': OWN, 'applied': FESTIVE}
            prefs.save()
            prefs2 = nx.LibraryPrefs.__new__(nx.LibraryPrefs)
            prefs2.PATH = path
            prefs2.__init__()
            self.assertEqual(prefs2.season, prefs.season)


class Offer(unittest.TestCase):
    DEC = date(2026, 12, 3)

    def test_offered_in_the_window_only(self):
        self.assertIsNotNone(seasons.should_offer(EMPTY, {}, self.DEC))
        self.assertIsNone(seasons.should_offer(EMPTY, {}, date(2026, 11, 30)))
        self.assertIsNone(seasons.should_offer(EMPTY, {}, date(2027, 1, 7), FEST))

    def test_once_per_season_across_the_new_year(self):
        block = {**EMPTY, 'offered': 2026}
        self.assertIsNone(seasons.should_offer(block, {}, self.DEC))
        self.assertIsNone(seasons.should_offer(block, {}, date(2027, 1, 4), FEST))
        self.assertIsNotNone(seasons.should_offer(block, {}, date(2027, 12, 2)))

    def test_not_over_the_festive_look_already(self):
        self.assertIsNone(seasons.should_offer(EMPTY, PRESETS['festive'][1], self.DEC))

    def test_try_keeps_the_own_look_and_what_it_applied(self):
        s = seasons.current(self.DEC)
        own = {**APPEARANCE_DEFAULT, 'theme': 'moon', 'scale': 1.15}
        got = seasons.after_try(EMPTY, own, s, self.DEC)
        self.assertEqual(got['offered'], 2026)
        self.assertEqual(got['restore']['theme'], 'moon')
        self.assertNotIn('scale', got['restore'])           # Size isn't part of a Look
        self.assertEqual(got['applied'], FESTIVE)

    def test_text_names_the_end(self):
        t = seasons.offer_text(seasons.SEASONS[0])
        self.assertIn("6 January", t)
        self.assertIn("Your own look comes back", t)
        self.assertNotIn("December", t)            # also shown 1-6 January


class Restore(unittest.TestCase):
    BLOCK = {'offered': 2026, 'restore': OWN, 'applied': FESTIVE}
    FESTIVE_AP = {**APPEARANCE_DEFAULT, **PRESETS['festive'][1]}

    def test_nothing_during_the_season(self):
        out, ap, back = seasons.settle(self.BLOCK, self.FESTIVE_AP, date(2027, 1, 6))
        self.assertEqual((out, ap, back), (self.BLOCK, None, False))

    def test_comes_back_on_7_january_when_unchanged(self):
        out, ap, back = seasons.settle(self.BLOCK, self.FESTIVE_AP, date(2027, 1, 7))
        self.assertTrue(back)
        self.assertEqual(seasons.look_part(ap), OWN)
        self.assertEqual(ap['scale'], self.FESTIVE_AP['scale'])
        self.assertIsNone(out['restore'])
        self.assertEqual(out['offered'], 2026)              # no new offer this season

    def test_a_look_the_user_changed_stays(self):
        changed = {**self.FESTIVE_AP, 'accent': 'gold'}
        out, ap, back = seasons.settle(self.BLOCK, changed, date(2027, 1, 7))
        self.assertEqual((ap, back), (None, False))
        self.assertEqual((out['restore'], out['applied']), (None, None))

    def test_a_later_season_also_restores(self):
        _, ap, back = seasons.settle(self.BLOCK, self.FESTIVE_AP, date(2027, 12, 2))
        self.assertTrue(back)

    def test_settle_prefs_saves_once_and_only_when_it_changed(self):
        class Prefs:
            saved = 0
            season = dict(Restore.BLOCK)
            appearance = dict(Restore.FESTIVE_AP)

            def save(self):
                self.saved += 1
        p = Prefs()
        self.assertFalse(seasons.settle_prefs(p, date(2026, 12, 20)))
        self.assertEqual(p.saved, 0)
        self.assertTrue(seasons.settle_prefs(p, date(2027, 2, 1)))
        self.assertEqual((p.saved, seasons.look_part(p.appearance)), (1, OWN))
        self.assertFalse(seasons.settle_prefs(p, date(2027, 2, 2)))
        self.assertEqual(p.saved, 1)


@unittest.skipIf(nx is None, "PyQt6 not installed")
class Worn(unittest.TestCase):
    """seasons.worn: the event is active while one of its Looks is worn."""
    FEST_AP = {**APPEARANCE_DEFAULT, **FESTIVE}

    def test_festive_look_is_worn(self):
        ev, knobs = seasons.worn(self.FEST_AP, seasons.events.clean_events(None))
        self.assertEqual(ev.key, 'festive')
        self.assertEqual(set(knobs), set(seasons.events.KNOBS))
        other = seasons.SEASONS[0].looks[1]                 # Frost, the second Look
        frost = {**APPEARANCE_DEFAULT, **seasons.look_part(normalize_appearance(other))}
        self.assertEqual(seasons.worn(frost, seasons.events.clean_events(None))[0].key, 'festive')

    def test_user_knob_wins(self):
        cat = (seasons.events.Event('k', "K", (1, 1), (1, 2), seasons.SEASONS[0].looks,
                                    knobs={'background': 'snow', 'logo': 'seal'}),)
        block = seasons.events.clean_events(None)
        block['by_key']['k'] = {'offered': None, 'tried': False, 'knobs': {'logo': 'default',
                                                                           'background': 'lasers'}}
        _, knobs = seasons.worn(self.FEST_AP, block, cat)
        self.assertEqual((knobs['logo'], knobs['background']), ('default', 'snow'))
        block['by_key']['k']['knobs'] = {'logo': 'vertical'}         # another event's: no (w-238)
        self.assertEqual(seasons.worn(self.FEST_AP, block, cat)[1]['logo'], 'seal')

    def test_own_look_is_none(self):
        self.assertIsNone(seasons.worn(normalize_appearance({}), seasons.events.clean_events(None)))
        self.assertIsNone(seasons.worn(self.FEST_AP, seasons.events.clean_events(None), ()))
        # the old Festive-only `season` block shape works too
        self.assertEqual(seasons.worn(self.FEST_AP, EMPTY)[0].key, 'festive')

    def test_snow_or_glow_changed_is_still_worn(self):
        block = seasons.events.clean_events(None)
        for extra in ({'snow': not self.FEST_AP['snow']}, {'glow': 'off'}, {'glow': 'subtle'}):
            ap = {**self.FEST_AP, **extra}
            self.assertEqual(seasons.worn(ap, block)[0].key, 'festive', extra)
        self.assertIsNone(seasons.worn({**self.FEST_AP, 'accent': 'teal'}, block))


class Sections(unittest.TestCase):
    """w-226: the Special events cards by state."""
    FIX = events_mod.catalogue(os.path.join(os.path.dirname(__file__), 'fixtures', 'events'))
    CAT = FEST + FIX

    def keys(self, today, state):
        return [s.key for s, _l, _o in seasons.event_sections(self.CAT, EMPTY, today)[state]]

    def test_now_coming_past(self):
        self.assertEqual(self.keys(date(2026, 12, 5), 'now'), ['festive'])
        self.assertEqual(self.keys(date(2026, 12, 5), 'coming'), ['showtime-test'])
        self.assertEqual(self.keys(date(2027, 3, 1), 'past'), ['showtime-test'])
        self.assertEqual(self.keys(date(2027, 3, 1), 'coming'), ['festive'])   # every year
        self.assertEqual(self.keys(date(2027, 2, 12), 'now'), ['showtime-test'])

    def test_coming_is_a_teaser_with_name_and_date(self):
        got = seasons.event_sections(self.CAT, EMPTY, date(2026, 12, 20))
        (ev, line, can_open), = got['coming']
        self.assertEqual((ev.name, line, can_open), ("Showtime Test", "Opens 10 Feb 2027", False))
        self.assertTrue(got['now'][0][2])
        self.assertEqual(got['now'][0][1], "Until 6 January")

    def test_past_offers_its_look_and_dates(self):
        (ev, line, can_open), = seasons.event_sections(
            self.CAT, EMPTY, date(2027, 3, 1))['past']
        self.assertTrue(can_open)
        self.assertEqual(line, "Ran 10 Feb to 24 Feb 2027")
        self.assertEqual(seasons.dates_text(seasons.SEASONS[0], date(2026, 12, 5)),
                         "1 Dec to 6 Jan")

    def test_coming_is_in_date_order(self):
        early = events_mod.Event('early', "Early", date(2027, 1, 5), date(2027, 1, 9),
                                 seasons.SEASONS[0].looks)
        got = seasons.event_sections(self.FIX + (early,), EMPTY, date(2026, 12, 20))['coming']
        self.assertEqual([e.key for e, _l, _o in got], ['early', 'showtime-test'])


class Back(unittest.TestCase):
    def test_back_restores_the_own_look_and_clears_the_borrow(self):
        s = seasons.SEASONS[0]
        block = seasons.after_try(seasons.events.clean_events(None),
                                  normalize_appearance({}), s, date(2026, 12, 3))
        self.assertTrue(seasons.can_go_back(block, 'festive'))
        self.assertFalse(seasons.can_go_back(block, 'other'))
        worn = {**normalize_appearance({}), **FESTIVE, 'scale': 1.25}
        new, ap = seasons.back_to_mine(block, worn)
        self.assertIsNone(new['borrowed'])
        self.assertEqual(seasons.look_part(ap), OWN)
        self.assertEqual(ap['scale'], 1.25)                  # only the Look part goes back

    def test_nothing_borrowed_is_none_and_old_shape_works(self):
        block = seasons.events.clean_events(None)
        self.assertEqual(seasons.back_to_mine(block, {}), (block, None))
        old = {'offered': 2026, 'restore': OWN, 'applied': FESTIVE}
        new, ap = seasons.back_to_mine(old, {**normalize_appearance({}), **FESTIVE})
        self.assertEqual(new, {'offered': 2026, 'restore': None, 'applied': None})
        self.assertEqual(seasons.look_part(ap), OWN)


class Window(unittest.TestCase):
    """The offer in the real window, offscreen: once, and Try it restyles once."""

    @classmethod
    def setUpClass(cls):
        cls._saved = (nx.cli_json, nx.LibraryPrefs.save, nx.CliQuery)
        set_gui('cli_json', lambda *a, **k: None)
        set_gui('CliQuery', lambda *a, **k: None)
        nx.LibraryPrefs.save = lambda self: None
        cls.win = nx.MainWindow()

    @classmethod
    def tearDownClass(cls):
        cls.win.close()
        cls.win.deleteLater()
        flush_deletes()
        del cls.win
        set_gui('cli_json', cls._saved[0])
        nx.LibraryPrefs.save = cls._saved[1]
        set_gui('CliQuery', cls._saved[2])

    def setUp(self):
        self.win.prefs.season = dict(EMPTY)
        self.win.prefs.appearance = normalize_appearance({})
        self.win._theatre = False
        self.toasts = []
        self.win.toast = lambda text, kind='info', action=None, timeout=0: \
            self.toasts.append((text, action, timeout))
        self.restyles = []
        self.win.set_appearance = lambda ap, save=True: self.restyles.append(ap)

    def tearDown(self):
        del self.win.toast, self.win.set_appearance

    def test_no_offer_in_tests_start_up(self):
        # _start only schedules it when NEXUS_NO_SETUP is unset; the sandbox sets it
        self.assertTrue(os.environ.get('NEXUS_NO_SETUP'))

    def test_offers_once_with_two_answers_and_no_timeout(self):
        self.assertTrue(self.win.offer_season(date(2026, 12, 3)))
        self.assertFalse(self.win.offer_season(date(2026, 12, 4)))
        self.assertEqual(len(self.toasts), 1)
        text, actions, timeout = self.toasts[0]
        self.assertEqual([a[0] for a in actions], ["Try it", "Not this year"])
        self.assertEqual(timeout, 0)
        self.assertEqual(self.win.prefs.season['offered'], 2026)
        self.assertEqual(self.restyles, [])                 # nothing changes until the click

    def test_no_offer_outside_the_window_or_in_theatre(self):
        self.assertFalse(self.win.offer_season(date(2026, 11, 20)))
        self.win._theatre = True
        self.assertFalse(self.win.offer_season(date(2026, 12, 3)))
        self.assertEqual(self.toasts, [])
        self.assertIsNone(self.win.prefs.season['offered'])  # asked again next start

    def test_try_it_restyles_once_and_keeps_the_own_look(self):
        self.win.offer_season(date(2026, 12, 3))
        dict(self.toasts[0][1])["Try it"]()
        self.assertEqual(len(self.restyles), 1)
        self.assertEqual(seasons.look_part(normalize_appearance(self.restyles[0])), FESTIVE)
        block = self.win.prefs.season
        self.assertEqual(block['restore'], OWN)
        self.assertEqual(block['applied'], FESTIVE)

    def test_not_this_year_changes_nothing(self):
        self.win.offer_season(date(2026, 12, 3))
        dict(self.toasts[0][1])["Not this year"]()
        self.assertEqual(self.restyles, [])
        self.assertIsNone(self.win.prefs.season['restore'])
        self.assertFalse(self.win.offer_season(date(2026, 12, 20), catalogue=FEST))


    def test_check_events_restores_and_offers_on_a_new_day(self):
        # Audit 2026-12-08: a Nexus left running (tray) still restores the
        # own look and makes the offer when the day turns; once a day.
        self.win.offer_season(date(2026, 12, 3), catalogue=FEST)
        dict(self.toasts[0][1])["Try it"]()
        self.win.prefs.appearance = normalize_appearance(self.restyles[-1])
        self.toasts.clear(), self.restyles.clear()
        saved_cat, self.win._events_cat = self.win._events_cat, FEST
        self.addCleanup(setattr, self.win, '_events_cat', saved_cat)
        self.win._event_day = date(2027, 1, 6)
        self.assertFalse(self.win.check_events(date(2027, 1, 6)))      # same day: nothing
        self.assertTrue(self.win.check_events(date(2027, 1, 7)))
        self.assertEqual(len(self.restyles), 1)
        self.assertEqual(seasons.look_part(normalize_appearance(self.restyles[0])), OWN)
        self.assertEqual(len(self.toasts), 1)                           # the restored text
        self.assertFalse(self.win.check_events(date(2027, 1, 7), force=True))

    def test_check_events_waits_for_theatre_and_offers_after(self):
        saved_cat, self.win._events_cat = self.win._events_cat, FEST
        self.addCleanup(setattr, self.win, '_events_cat', saved_cat)
        self.win._theatre = True
        self.assertFalse(self.win.check_events(date(2026, 12, 3), force=True))
        self.win._theatre = False
        self.assertTrue(self.win.check_events(date(2026, 12, 3), force=True))
        self.assertEqual([a[0] for a in self.toasts[0][1]], ["Try it", "Not this year"])


FEST_EV = seasons.SEASONS[0]
VESP_EV = events_mod.Event(
    'vespers', "Vespers", date(2026, 12, 8), date(2026, 12, 25),
    ({'key': 'vespers', 'name': "Vespers", 'theme': 'midnight', 'accent': '#dc4851',
      'partner': 'none', 'glow': 'subtle', 'corners': 'sharp', 'snow': False},),
    game="A Game", priority=1, free=True)
PRIO = (FEST_EV, VESP_EV)                 # file order: Festive first, Vespers wins by priority
VESPERS = seasons.season_look(VESP_EV)


class Priority(unittest.TestCase):
    """w-238: a release event (priority 1) beats Festive inside its window;
    Festive's borrow waits under it and comes back on 26 December."""
    IN, AFTER, FEST_END = date(2026, 12, 10), date(2026, 12, 26), date(2027, 1, 7)
    OWN_AP = {**APPEARANCE_DEFAULT, 'theme': 'moon'}
    FEST_AP = {**APPEARANCE_DEFAULT, **FESTIVE}
    VESP_AP = {**APPEARANCE_DEFAULT, **VESPERS}

    def empty(self):
        return events_mod.clean_events(None)

    def festive_borrowed(self):
        """Festive tried on 3 December over the user's own look."""
        return seasons.after_try(self.empty(), self.OWN_AP, FEST_EV, date(2026, 12, 3))

    def nested(self):
        block = seasons.mark_offered(self.festive_borrowed(), VESP_EV, self.IN)
        return seasons.after_try(block, self.FEST_AP, VESP_EV, self.IN)

    def test_current_is_the_highest_priority(self):
        for d, want in ((date(2026, 12, 7), 'festive'), (date(2026, 12, 8), 'vespers'),
                        (date(2026, 12, 25), 'vespers'), (self.AFTER, 'festive')):
            self.assertEqual(seasons.current(d, PRIO).key, want, d)

    def test_vespers_is_offered_first(self):
        self.assertIs(seasons.should_offer(self.empty(), self.OWN_AP, self.IN, PRIO), VESP_EV)

    def test_festive_wearer_is_offered_vespers_once(self):
        block = self.festive_borrowed()
        self.assertIs(seasons.should_offer(block, self.FEST_AP, self.IN, PRIO), VESP_EV)
        block = seasons.mark_offered(block, VESP_EV, self.IN)
        self.assertIsNone(seasons.should_offer(block, self.FEST_AP, date(2026, 12, 11), PRIO))

    def test_no_lower_priority_offer_over_a_borrow(self):
        block = seasons.after_try(self.empty(), self.OWN_AP, VESP_EV, self.IN)
        self.assertIsNone(seasons.should_offer(block, self.VESP_AP, self.IN, PRIO))
        self.assertIsNone(seasons.should_offer(self.nested(), self.VESP_AP, self.IN, PRIO))

    def test_try_nests_festive_under_vespers(self):
        b = self.nested()['borrowed']
        self.assertEqual((b['key'], b['restore'], b['applied']), ('vespers', FESTIVE, VESPERS))
        self.assertEqual(b['then'], self.festive_borrowed()['borrowed'])
        self.assertEqual(seasons.look_part(normalize_appearance(b['then']['restore'])),
                         seasons.look_part(normalize_appearance(self.OWN_AP)))

    def test_festive_is_back_on_26_december_then_own_look_on_7_january(self):
        block = self.nested()
        self.assertEqual(seasons.settle(block, self.VESP_AP, date(2026, 12, 25), PRIO),
                         (block, None, False))
        out, ap, back = seasons.settle(block, self.VESP_AP, self.AFTER, PRIO)
        self.assertTrue(back)
        self.assertEqual(seasons.look_part(ap), FESTIVE)
        self.assertEqual(out['borrowed'], self.festive_borrowed()['borrowed'])   # active again
        out2, ap2, back2 = seasons.settle(out, ap, self.FEST_END, PRIO)
        self.assertTrue(back2)
        self.assertEqual(seasons.look_part(ap2), seasons.look_part(normalize_appearance(self.OWN_AP)))
        self.assertIsNone(out2['borrowed'])

    def test_both_over_at_once_brings_the_own_look(self):
        out, ap, back = seasons.settle(self.nested(), self.VESP_AP, date(2027, 1, 9), PRIO)
        self.assertTrue(back)
        self.assertEqual(seasons.look_part(ap), seasons.look_part(normalize_appearance(self.OWN_AP)))
        self.assertIsNone(out['borrowed'])

    def test_a_look_changed_during_vespers_stays_and_both_borrows_go(self):
        changed = {**self.VESP_AP, 'accent': 'gold'}
        out, ap, back = seasons.settle(self.nested(), changed, self.AFTER, PRIO)
        self.assertEqual((ap, back, out['borrowed']), (None, False, None))

    def own_look(self):
        return seasons.look_part(normalize_appearance(self.OWN_AP))

    def test_trying_festive_while_vespers_is_worn_keeps_the_own_look_innermost(self):
        plain = seasons.after_try(self.empty(), self.OWN_AP, VESP_EV, self.IN)
        for start in (self.nested(), plain):
            block = seasons.after_try(start, self.VESP_AP, FEST_EV, date(2026, 12, 12))
            b = block['borrowed']
            self.assertEqual(b['key'], 'festive')
            out, ap, back = seasons.settle(block, self.FEST_AP, self.AFTER, PRIO)
            self.assertEqual((out, ap, back), (block, None, False))    # Festive stays
            out, ap, back = seasons.settle(block, self.FEST_AP, self.FEST_END, PRIO)
            self.assertTrue(back)
            self.assertEqual(seasons.look_part(ap), self.own_look())
            self.assertIsNone(out['borrowed'])

    def test_trying_a_third_event_keeps_the_deepest_borrow(self):
        third = dataclasses.replace(VESP_EV, key='third', name='Third')
        block = seasons.after_try(self.nested(), self.VESP_AP, third, self.IN)
        b = block['borrowed']
        self.assertEqual((b['key'], b['then']['key']), ('third', 'festive'))
        self.assertNotIn('then', b['then'])
        self.assertEqual(b['then']['restore'], self.festive_borrowed()['borrowed']['restore'])

    def test_trying_the_worn_event_again_keeps_its_restore(self):
        block = seasons.after_try(self.nested(), self.VESP_AP, VESP_EV, self.IN)
        self.assertEqual(block['borrowed'], self.nested()['borrowed'])

    def test_a_declined_vespers_is_no_festive_offer_in_its_window(self):
        block = seasons.mark_offered(self.empty(), VESP_EV, self.IN)       # declined
        for d in (date(2026, 12, 8), self.IN, date(2026, 12, 25)):
            self.assertIsNone(seasons.should_offer(block, self.OWN_AP, d, PRIO), d)
        self.assertIs(seasons.should_offer(block, self.OWN_AP, self.AFTER, PRIO), FEST_EV)
        self.assertIs(seasons.should_offer(self.empty(), self.OWN_AP, date(2026, 12, 7), PRIO),
                      FEST_EV)

    def test_settle_prefs_says_festive_is_back(self):
        test = self

        class Prefs:
            events = test.nested()
            appearance = dict(test.VESP_AP)
            saved = 0

            def save(self):
                self.saved += 1
        p = Prefs()
        self.assertEqual(seasons.settle_prefs(p, self.AFTER, PRIO), "The Festive look is back.")
        self.assertEqual(seasons.look_part(p.appearance), FESTIVE)
        self.assertEqual(p.events['borrowed']['key'], 'festive')

    def test_glow_or_snow_changed_while_worn_still_restores(self):
        # Audit 2026-12-08: turning Glow off calms an event; it is still worn
        # (worn() ignores Glow and Snow), so the restore must still run.
        calmed = {**self.VESP_AP, 'glow': 'off', 'snow': True}
        plain = seasons.after_try(self.empty(), self.OWN_AP, VESP_EV, self.IN)
        out, ap, back = seasons.settle(plain, calmed, self.AFTER, PRIO)
        self.assertTrue(back)
        self.assertEqual(seasons.look_part(ap), self.own_look())
        self.assertIsNone(out['borrowed'])

    def test_festive_glow_changed_then_vespers_still_unwinds_both(self):
        fest = {**self.FEST_AP, 'glow': 'off'}
        block = seasons.after_try(self.festive_borrowed(), fest, VESP_EV, self.IN)
        out, ap, back = seasons.settle(block, {**self.VESP_AP, 'glow': 'off'}, self.AFTER, PRIO)
        self.assertTrue(back)
        self.assertEqual(out['borrowed']['key'], 'festive')
        out2, ap2, back2 = seasons.settle(out, ap, self.FEST_END, PRIO)
        self.assertTrue(back2)
        self.assertEqual(seasons.look_part(ap2), self.own_look())

    def test_back_to_mine_goes_to_the_innermost_own_look(self):
        block, ap = seasons.back_to_mine(self.nested(), self.VESP_AP)
        self.assertIsNone(block['borrowed'])
        self.assertEqual(seasons.look_part(ap), seasons.look_part(normalize_appearance(self.OWN_AP)))

    def test_then_survives_the_saved_block(self):
        block = self.nested()
        again = events_mod.clean_events(block, events_mod.legacy_view(block), seasons.clean_look)
        self.assertEqual(again['borrowed'], block['borrowed'])
        legacy = events_mod.legacy_view(block)
        self.assertEqual((legacy['restore'], legacy['applied']), (None, None))   # top is Vespers


if __name__ == '__main__':
    unittest.main()
