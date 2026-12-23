"""Theme events (w-197): one data file per event (nexus/data/events/<key>.toml)
read by one engine (nexus/events.py) for dates, looks, knobs, the offer and
the restore. Dates are always passed in: nothing here reads the clock."""

import json
import tempfile
import tomllib
import unittest
from datetime import date
from fnmatch import fnmatch
from pathlib import Path

import tests.sandbox  # noqa: E402,F401  (HOME -> a temp dir; before any nexus import)

from nexus import events  # noqa: E402

FESTIVE_LOOK = '''
[[looks]]
key = "{look}"
name = "{name}"
theme = "evergreen"
accent = "#e5605a"
partner = "#f2c46d"
glow = "vivid"
corners = "round"
snow = true
'''


def event_toml(key='showtime', name="Showtime", start='2027-02-10', end='2027-02-24',
               extra='', look=None):
    """A minimal fixed-range (or recurring, with "MM-DD" strings) event file."""
    quote = (lambda v: f'"{v}"') if len(start) == 5 else (lambda v: v)
    return (f'key = "{key}"\nname = "{name}"\nstart = {quote(start)}\nend = {quote(end)}\n'
            f'{extra}\n' + FESTIVE_LOOK.format(look=look or f'{key}-look', name=name))


def write_events(d, files: dict) -> Path:
    d = Path(d)
    for fname, text in files.items():
        (d / fname).write_text(text, encoding='utf-8')
    return d


def one(text):
    with tempfile.TemporaryDirectory() as d:
        cat = events.catalogue(write_events(d, {'e.toml': text}))
    return cat[0] if cat else None


class Load(unittest.TestCase):
    def test_festive_file_loads(self):
        cat = events.catalogue()
        festive = next(e for e in cat if e.key == 'festive')
        self.assertEqual(festive.name, "Festive")
        self.assertEqual((festive.start, festive.end), ((12, 1), (1, 6)))
        self.assertTrue(festive.recurring)
        self.assertEqual(festive.look, 'festive')
        self.assertEqual([lk['key'] for lk in festive.looks], ['festive', 'frost'])
        self.assertEqual([t['key'] for t in festive.themes], ['evergreen', 'frost'])

    def test_bad_file_skipped_with_a_log_line(self):
        with tempfile.TemporaryDirectory() as d:
            write_events(d, {'a.toml': event_toml(), 'b.toml': 'key = "broken\n',
                             'c.toml': event_toml(key='nodates', extra='').replace(
                                 'start = 2027-02-10\n', '')})
            with self.assertLogs('nexus.events', 'WARNING') as logs:
                cat = events.catalogue(Path(d))
        self.assertEqual([e.key for e in cat], ['showtime'])
        self.assertEqual(len(logs.output), 2)
        self.assertTrue(any('b.toml' in line for line in logs.output))
        self.assertTrue(any('c.toml' in line for line in logs.output))

    def test_unknown_knobs_ignored(self):
        with self.assertLogs('nexus.events', 'WARNING') as logs:
            ev = one(event_toml(extra='[knobs]\nbackground = "snow"\nlasers = true\n'
                                'confetti = "lots"\n'))
        self.assertEqual(len(logs.output), 2)
        self.assertEqual(ev.knobs, {'background': 'snow'})

    def test_bad_text_fields_skipped_with_a_log_line(self):
        for text in ('{foo}', '{}', '{0}', '{name.x}', '{name'):
            with self.assertLogs('nexus.events', 'WARNING') as logs:
                ev = one(event_toml(extra=f'offer = "{text}"'))
            self.assertIsNone(ev, text)
            self.assertIn('e.toml', logs.output[0])

    def test_duplicate_key_skipped(self):
        with tempfile.TemporaryDirectory() as d:
            write_events(d, {'a.toml': event_toml(name="First"),
                             'b.toml': event_toml(name="Second", look='other')})
            with self.assertLogs('nexus.events', 'WARNING') as logs:
                cat = events.catalogue(Path(d))
        self.assertEqual([e.name for e in cat], ["First"])
        self.assertIn('b.toml', logs.output[0])

    def test_game_is_plain_text(self):
        self.assertEqual(one(event_toml(extra='game = "  Stranger   Than Heaven "')).game,
                         "Stranger Than Heaven")
        for bad in ('game = "<b>Logo</b>"', 'game = 5', 'game = "x\\ny"'):
            with self.assertLogs('nexus.events', 'WARNING'):
                ev = one(event_toml(extra=bad))
            self.assertIsNone(ev.game, bad)



FIXED = events.Event('showtime', "Showtime", date(2027, 2, 10), date(2027, 2, 24),
                     ({'key': 'showtime-look', 'name': "Showtime", 'theme': 'midnight',
                       'accent': '#e8692c', 'partner': '#e8b23a', 'glow': 'vivid',
                       'corners': 'sharp', 'snow': False},), game="Stranger Than Heaven")
WINTER = events.Event('winter', "Winter", (12, 20), (1, 10), FIXED.looks)


class Dates(unittest.TestCase):
    def test_fixed_range_now_coming_past(self):
        for d, want in ((date(2027, 2, 9), 'coming'), (date(2027, 2, 10), 'now'),
                        (date(2027, 2, 24), 'now'), (date(2027, 2, 25), 'past'),
                        (date(2028, 2, 12), 'past')):
            self.assertEqual(events.status(FIXED, d), want, d)
        self.assertEqual(events.window_end(FIXED, date(2027, 1, 1)), date(2027, 2, 24))

    def test_recurring_wraps_and_is_never_past(self):
        for d, want in ((date(2026, 12, 19), 'coming'), (date(2026, 12, 20), 'now'),
                        (date(2027, 1, 10), 'now'), (date(2027, 1, 11), 'coming'),
                        (date(2027, 7, 1), 'coming')):
            self.assertEqual(events.status(WINTER, d), want, d)
        self.assertEqual(events.window_end(WINTER, date(2026, 12, 25)), date(2027, 1, 10))
        self.assertEqual(events.window_end(WINTER, date(2027, 1, 3)), date(2027, 1, 10))
        self.assertEqual(events.window_end(WINTER, date(2027, 3, 1)), date(2028, 1, 10))

    def test_window_id_is_start_year(self):
        self.assertEqual(events.window_id(WINTER, date(2026, 12, 20)), 2026)
        self.assertEqual(events.window_id(WINTER, date(2027, 1, 10)), 2026)
        self.assertEqual(events.window_id(WINTER, date(2027, 12, 20)), 2027)
        self.assertEqual(events.window_id(FIXED, date(2027, 2, 12)), 2027)
        self.assertEqual(events.end_text(WINTER), "10 January")
        self.assertEqual(events.end_text(FIXED), "24 February")



class Parse(unittest.TestCase):
    """Optional appid and release on an event file (w-223..w-226 kit)."""

    def test_appid_and_release_optional(self):
        ev = one(event_toml())
        self.assertEqual((ev.appid, ev.release), (None, None))
        ev = one(event_toml(extra='appid = 2345\nrelease = 2027-02-12'))
        self.assertEqual((ev.appid, ev.release), (2345, date(2027, 2, 12)))

    def test_bad_appid_ignored_with_log(self):
        for bad in ('appid = "12"', 'appid = true', 'appid = -3', 'appid = 1.5'):
            with self.assertLogs('nexus.events', 'WARNING') as logs:
                ev = one(event_toml(extra=bad))
            self.assertIsNone(ev.appid, bad)
            self.assertIn('e.toml', logs.output[0])
        with self.assertLogs('nexus.events', 'WARNING'):
            ev = one(event_toml(extra='release = "soon"'))
        self.assertIsNone(ev.release)


class Stops(unittest.TestCase):
    STOPS = ''.join(f'[[stops]]\nplace = "{p}"\nyear = {y}\n'
                    for p, y in (("Ona", 1901), ("Twill", 1920), ("Trey", 1950)))

    def test_the_days_are_shared_in_order(self):
        ev = one(event_toml(start='2027-02-10', end='2027-02-16', extra=self.STOPS))   # 7 days
        self.assertEqual(ev.stops[1], {'place': "Twill", 'year': 1920})
        got = [events.stop_on(ev, date(2027, 2, d)) for d in range(9, 18)]
        self.assertEqual(got, [None, 0, 0, 0, 1, 1, 2, 2, None])

    def test_over_the_new_year(self):
        ev = one(event_toml(start='12-30', end='01-04', extra=self.STOPS))
        got = [events.stop_on(ev, d) for d in (date(2026, 12, 30), date(2027, 1, 1),
                                               date(2027, 1, 4), date(2027, 1, 5))]
        self.assertEqual(got, [0, 1, 2, None])

    def test_a_bad_stop_is_left_out(self):
        bad = '[[stops]]\nplace = "<b>"\nyear = 1900\n[[stops]]\nplace = "Ona"\nyear = "x"\n'
        with self.assertLogs('nexus.events', 'WARNING'):
            ev = one(event_toml(extra=bad))
        self.assertEqual(ev.stops, ())
        self.assertIsNone(events.stop_on(ev, date(2027, 2, 12)))


class Knobs(unittest.TestCase):
    EV = events.Event('k', "K", (1, 1), (1, 2), FIXED.looks,
                      knobs={'background': 'snow', 'confetti': True, 'logo': 'seal'})

    def test_defaults_lt_event_lt_user(self):
        got = events.resolve_knobs(self.EV, {'confetti': False})
        self.assertEqual(set(got), set(events.KNOBS))
        self.assertEqual(got['cover_screen'], events.KNOBS['cover_screen'][0])   # default
        self.assertEqual(got['background'], 'snow')                              # event
        self.assertEqual(got['logo'], 'seal')
        self.assertIs(got['confetti'], False)                                    # user

    def test_user_value_outside_choices_dropped(self):
        got = events.resolve_knobs(self.EV, {'background': 'lasers', 'confetti': 1,
                                             'logo': None})
        self.assertEqual((got['background'], got['confetti'], got['logo']),
                         ('snow', True, 'seal'))
        self.assertEqual(events.resolve_knobs(self.EV, 'junk'),
                         events.resolve_knobs(self.EV, {}))

    def test_a_look_may_have_its_own_value(self):
        looks = '''[[looks]]
key = "%s"
name = "N"
theme = "nexus"
accent = "gold"
partner = "none"
glow = "subtle"
corners = "sharp"
'''
        with self.assertLogs('nexus.events', 'WARNING') as logs:
            ev = one('key = "t"\nname = "T"\nstart = "01-01"\nend = "01-02"\n' + looks % 'dark'
                     + looks % 'light' + '[looks.knobs]\nlogo = "seal"\nsounds = true\n'
                     + '[knobs]\nlogo = "vertical"\n')
        self.assertIn('sounds', logs.output[0])                 # not in [knobs]: no such choice
        self.assertEqual([lk['knobs'] for lk in ev.looks], [{}, {'logo': 'seal'}])
        for look, want in ((None, 'vertical'), ('dark', 'vertical'), ('light', 'seal')):
            self.assertEqual(events.resolve_knobs(ev, {}, look)['logo'], want)
            self.assertEqual(events.resolve_knobs(ev, {'logo': 'default'}, look)['logo'],
                             'default')                         # the user's wins on every Look
        self.assertEqual(events.knob_choices(ev, 'logo'), ('default', 'vertical', 'seal'))

    def test_background_presets_validate(self):
        spec = events.KNOBS['background']
        for v in ('none', 'snow', 'grain', 'dots', 'tint'):        # only grows
            self.assertIn(v, spec[1])
        self.assertEqual(spec[0], 'none')
        self.assertEqual(events.KNOBS['background_strength'], ('subtle', ('off', 'subtle', 'full')))
        ev = one(event_toml(extra='[knobs]\nbackground = "grain"\nbackground_strength = "full"'))
        self.assertEqual(ev.knobs, {'background': 'grain', 'background_strength': 'full'})
        self.assertEqual(events.resolve_knobs(ev, {'background_strength': 'off'})
                         ['background_strength'], 'off')
        self.assertEqual(events.resolve_knobs(ev, {'background_strength': 'max'})
                         ['background_strength'], 'full')           # unknown falls back
        self.assertEqual(events.resolve_knobs(self.EV, {})['background_strength'], 'subtle')

    def test_listed_sounds_are_offered_and_start_off(self):
        ev = next(e for e in events.bundled() if e.key == 'showtime')
        self.assertEqual(events.knob_choices(ev, 'sounds'), (False, True))
        self.assertIs(events.resolve_knobs(ev, {})['sounds'], False)
        self.assertIs(events.resolve_knobs(ev, {'sounds': True})['sounds'], True)
        self.assertEqual(events.knob_choices(ev, 'confetti'), (False,))

    def test_knob_event_does_not_support_ignored(self):
        got = events.resolve_knobs(self.EV, {'sounds': True, 'cover_screen': 'subtle'})
        self.assertIs(got['sounds'], False)
        self.assertEqual(got['cover_screen'], 'off')



OWN = {'theme': 'rose-pine', 'accent': 'iris'}          # stand-ins: the block only keeps them
LOOK = {'theme': 'evergreen', 'accent': '#e5605a'}
EMPTY = {'offer': True, 'restore': True, 'borrowed': None, 'by_key': {}}


class Block(unittest.TestCase):
    def test_junk_is_empty(self):
        for raw in (None, 'x', 5, [], {}, {'offer': 'yes', 'by_key': [1], 'borrowed': 3},
                    {'by_key': {'BAD KEY': {}, 'ok': 'x'}}):
            self.assertEqual(events.clean_events(raw, None), EMPTY, raw)
        got = events.clean_events({'offer': False, 'by_key': {'ok': {
            'offered': True, 'tried': 1, 'knobs': {'background': 'snow'}}}}, None)
        self.assertIs(got['offer'], True)           # always on since 2026-12-08
        self.assertEqual(got['by_key'], {'ok': {'offered': None, 'tried': False,
                                                'knobs': {'background': 'snow'}}})

    def test_old_season_migrates_to_festive(self):
        got = events.clean_events(None, {'offered': 2026, 'restore': OWN, 'applied': LOOK})
        self.assertEqual(got['by_key'], {'festive': {'offered': 2026, 'tried': True,
                                                     'knobs': {}}})
        self.assertEqual(got['borrowed'], {'key': 'festive', 'window': 2026,
                                           'restore': OWN, 'applied': LOOK})
        got = events.clean_events(None, {'offered': 2025, 'restore': None, 'applied': None})
        self.assertEqual((got['by_key']['festive']['offered'], got['borrowed']), (2025, None))
        self.assertEqual(events.clean_events(None, {'offered': None}), EMPTY)

    def test_a_newer_offer_from_an_older_nexus_counts(self):
        """0.5.7 after a downgrade only writes `season`: its later offer wins."""
        block = {**EMPTY, 'by_key': {'festive': {'offered': 2026}}}
        got = events.clean_events(block, {'offered': 2027})
        self.assertEqual(got['by_key']['festive']['offered'], 2027)
        self.assertEqual(events.clean_events(block, {'offered': 2025})
                         ['by_key']['festive']['offered'], 2026)

    def test_a_try_in_an_older_nexus_is_kept(self):
        """Lost restore: 0.5.7 ran Try it after a downgrade; only `season` has it."""
        block = {**EMPTY, 'by_key': {'festive': {'offered': 2025}}}
        got = events.clean_events(block, {'offered': 2026, 'restore': OWN, 'applied': LOOK})
        self.assertEqual(got['borrowed'], {'key': 'festive', 'window': 2026,
                                           'restore': OWN, 'applied': LOOK})
        self.assertTrue(got['by_key']['festive']['tried'])

    def test_a_restore_an_older_nexus_ran_is_not_replayed(self):
        """Replayed restore: 0.5.7 brought the look back and cleared `season`."""
        block = events.clean_events(None, {'offered': 2026, 'restore': OWN, 'applied': LOOK})
        got = events.clean_events(block, {'offered': 2026, 'restore': None, 'applied': None})
        self.assertIsNone(got['borrowed'])
        self.assertEqual(got['by_key']['festive']['offered'], 2026)

    def test_another_events_borrowed_look_stays_when_season_matches(self):
        block = {**EMPTY, 'borrowed': {'key': 'showtime', 'window': 2027,
                                       'restore': OWN, 'applied': LOOK}}
        got = events.clean_events(block, events.legacy_view(block))
        self.assertEqual(got['borrowed'], block['borrowed'])

    def test_borrowed_needs_both_looks_and_a_known_shape(self):
        bad = {'key': 'festive', 'window': 2026, 'restore': OWN}
        self.assertIsNone(events.clean_events({'borrowed': bad}, None)['borrowed'])
        good = {**bad, 'applied': LOOK}
        self.assertEqual(events.clean_events({'borrowed': good}, None)['borrowed'], good)

    def test_season_view_reads_and_writes_through(self):
        block = events.clean_events(None, {'offered': 2026, 'restore': OWN, 'applied': LOOK})
        view = events.legacy_view(block)
        self.assertEqual(view, {'offered': 2026, 'restore': OWN, 'applied': LOOK})
        cleared = events.with_legacy(block, {'offered': None, 'restore': None, 'applied': None})
        self.assertEqual((cleared['borrowed'], cleared['by_key']['festive']['offered']),
                         (None, None))
        other = {**block, 'borrowed': {**block['borrowed'], 'key': 'showtime'}}
        self.assertEqual(events.legacy_view(other)['restore'], None)
        self.assertEqual(events.with_legacy(other, events.legacy_view(other))['borrowed'],
                         other['borrowed'])                 # another event's stays


    def test_prefs_round_trip_writes_season_too(self):
        try:
            from nexus.gui.prefs import LibraryPrefs
            from nexus.gui.seasons import look_part, season_look, SEASONS
            from nexus.gui.theme import normalize_appearance
        except ImportError:
            self.skipTest("PyQt6 not installed")
        own, festive = look_part(normalize_appearance({})), season_look(SEASONS[0])
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / 'library.json'
            path.write_text(json.dumps({'season': {'offered': 2026, 'restore': own,
                                                   'applied': festive},
                                        'events': None}))
            prefs = LibraryPrefs.__new__(LibraryPrefs)
            prefs.PATH = path
            prefs.__init__()
            self.assertEqual(prefs.events['borrowed']['key'], 'festive')
            self.assertEqual(prefs.season['restore'], own)
            prefs.events = {**prefs.events, 'offer': True}
            prefs.save()
            saved = json.loads(path.read_text())
            self.assertIs(saved['events']['offer'], True)
            self.assertEqual(saved['season'], {'offered': 2026, 'restore': own,
                                               'applied': festive})   # 0.5.7 can still read it
            prefs2 = LibraryPrefs.__new__(LibraryPrefs)
            prefs2.PATH = path
            prefs2.__init__()
            self.assertEqual(prefs2.events, prefs.events)



def gui_theme(test):
    try:
        from nexus.gui import theme
    except ImportError:
        test.skipTest("PyQt6 not installed")
    return theme


class Looks(unittest.TestCase):
    def test_festive_toml_registers_same_presets(self):
        """The 0.5.7 literals, word for word, now come from festive.toml."""
        theme = gui_theme(self)
        self.assertEqual(theme.THEMES['evergreen'], ("Evergreen", {
            'base': '#0c1612', 'surface': '#12201a', 'overlay': '#1a2d24',
            'overlay_hi': '#284236', 'text': '#f1f4ec', 'subtle': '#d3dccf',
            'muted': '#93a698'}))
        self.assertEqual(theme.THEMES['frost'], ("Frost", {
            'base': '#eef3f8', 'surface': '#ffffff', 'overlay': '#e1e9f2',
            'overlay_hi': '#c9d5e3', 'text': '#18263a', 'subtle': '#3a4b62',
            'muted': '#5c6e86', 'kind': 'light', **theme.DAWN_STATUS}))
        # events register by file name: Festive first, then Showtime's, then Vespers' (w-238).
        # A git-excluded "<key>-try" copy (an event dated to try it live) is left out.
        def shipped(keys):
            return [k for k in keys if not k.endswith('-try')]
        self.assertEqual(shipped(theme.THEMES)[-5:],
                         ['evergreen', 'frost', 'showroom', 'poster', 'vespers'])
        self.assertEqual(shipped(theme.PRESETS)[-5:],
                         ['festive', 'frost', 'showroom', 'poster', 'vespers'])
        self.assertEqual(theme.PRESETS['festive'], ("Festive", {
            'theme': 'evergreen', 'accent': '#e5605a', 'partner': '#f2c46d',
            'glow': 'vivid', 'corners': 'round', 'snow': True}))
        self.assertEqual(theme.EVENT_LOOKS['festive'], 'festive')

    def test_event_cannot_override_builtin(self):
        theme = gui_theme(self)
        themes, presets = dict(theme.THEMES), dict(theme.PRESETS)
        clash = events.Event('clash', "Clash", (1, 1), (1, 2),
                             ({**FIXED.looks[0], 'key': 'neon'},
                              {**FIXED.looks[0], 'key': 'fine', 'theme': 'midnight'},
                              {**FIXED.looks[0], 'key': 'nope', 'theme': 'missing'},
                              {**FIXED.looks[0], 'key': 'glowy', 'glow': 'blinding'}),
                             ({'key': 'midnight', 'name': "Mine", **dict.fromkeys(
                                 events.PALETTE, '#000000'), 'kind': 'dark',
                               'status': 'dark'},))
        with self.assertLogs('nexus.gui.theme', 'WARNING') as logs:
            theme.register_event_looks((clash,), themes, presets, {})
        self.assertEqual(len(logs.output), 4)          # midnight, neon, nope, glowy
        self.assertEqual(themes['midnight'], theme.THEMES['midnight'])
        self.assertEqual(presets['neon'], theme.PRESETS['neon'])
        self.assertEqual(set(presets) - set(theme.PRESETS), {'fine'})



class FixedEvent(unittest.TestCase):
    """The offer and restore rules for any event, on an injected catalogue."""
    IN, AFTER = date(2027, 2, 12), date(2027, 2, 25)

    def setUp(self):
        gui_theme(self)
        from nexus.gui import seasons
        from nexus.gui.theme import APPEARANCE_DEFAULT
        self.s = seasons
        self.cat = (FIXED,)
        self.own_ap = {**APPEARANCE_DEFAULT, 'theme': 'moon'}
        self.own = seasons.look_part(self.own_ap)
        self.empty = events.clean_events(None)

    def offer(self, block, today, ap=None):
        return self.s.should_offer(block, ap or self.own_ap, today, seasons=self.cat)

    def tried(self):
        return self.s.after_try(self.empty, self.own_ap, FIXED, self.IN)

    def test_offer_once_per_window(self):
        self.assertIsNone(self.offer(self.empty, date(2027, 2, 9)))
        self.assertIs(self.offer(self.empty, self.IN), FIXED)
        block = self.s.mark_offered(self.empty, FIXED, self.IN)
        self.assertEqual(block['by_key']['showtime']['offered'], 2027)
        self.assertIsNone(self.offer(block, date(2027, 2, 20)))
        self.assertIsNone(self.offer(self.empty, self.AFTER))           # past: never
        self.assertIn("24 February", self.s.offer_text(FIXED))

    def test_restore_after_end(self):
        block = self.tried()
        self.assertEqual(block['borrowed']['key'], 'showtime')
        self.assertTrue(block['by_key']['showtime']['tried'])
        worn = {**self.own_ap, **self.s.season_look(FIXED)}
        self.assertEqual(self.s.settle(block, worn, date(2027, 2, 24), seasons=self.cat),
                         (block, None, False))
        out, ap, back = self.s.settle(block, worn, self.AFTER, seasons=self.cat)
        self.assertTrue(back)
        self.assertEqual(self.s.look_part(ap), self.own)
        self.assertIsNone(out['borrowed'])

    def test_offer_switch_off(self):
        self.assertIsNone(self.offer({**self.empty, 'offer': False}, self.IN))

    def test_restore_switch_off_keeps_look(self):
        block = {**self.tried(), 'restore': False}
        worn = {**self.own_ap, **self.s.season_look(FIXED)}
        out, ap, back = self.s.settle(block, worn, self.AFTER, seasons=self.cat)
        self.assertEqual((ap, back, out['borrowed']), (None, False, None))

    def test_no_second_offer_while_borrowed(self):
        other = events.Event('other', "Other", (2, 1), (2, 28), FIXED.looks)
        block = self.tried()
        self.assertIsNone(self.s.should_offer(block, {}, self.IN, seasons=(FIXED, other)))
        self.assertIs(self.s.should_offer(self.empty, {}, self.IN, seasons=(other, FIXED)),
                      other)

    def test_settle_prefs_returns_the_event_restore_text(self):
        test = self
        worn = {**self.own_ap, **self.s.season_look(FIXED)}

        class Prefs:
            events = test.tried()
            appearance = dict(worn)
            saved = 0

            def save(self):
                self.saved += 1
        p = Prefs()
        self.assertIsNone(self.s.settle_prefs(p, self.IN, seasons=self.cat))
        self.assertEqual(self.s.settle_prefs(p, self.AFTER, seasons=self.cat),
                         "Your own look is back. The Showtime look stays in Settings \u2192 Looks.")
        self.assertEqual((p.saved, self.s.look_part(p.appearance)), (1, self.own))



class WindowFixed(unittest.TestCase):
    """The offer of a fixed-range event in the real window, offscreen."""

    @classmethod
    def setUpClass(cls):
        try:
            from tests.test_gui_layout import nx, flush_deletes
        except ImportError:
            nx = None
        if nx is None:
            raise unittest.SkipTest("PyQt6 not installed")
        from tests.patching import set_gui
        cls.nx, cls.flush, cls.set_gui = nx, flush_deletes, set_gui
        cls._saved = (nx.cli_json, nx.LibraryPrefs.save, nx.CliQuery)
        set_gui('cli_json', lambda *a, **k: None)
        set_gui('CliQuery', lambda *a, **k: None)
        nx.LibraryPrefs.save = lambda self: None
        cls.win = nx.MainWindow()

    @classmethod
    def tearDownClass(cls):
        cls.win.close()
        cls.win.deleteLater()
        cls.flush()
        del cls.win
        cls.set_gui('cli_json', cls._saved[0])
        cls.nx.LibraryPrefs.save = cls._saved[1]
        cls.set_gui('CliQuery', cls._saved[2])

    def setUp(self):
        self.win.prefs.events = events.clean_events(None)
        self.win.prefs.appearance = self.nx.normalize_appearance({})
        self.win._theatre = False
        self.toasts, self.restyles = [], []
        self.win.toast = lambda text, kind='info', action=None, timeout=0: \
            self.toasts.append((text, action, timeout))
        self.win.set_appearance = lambda ap, save=True: self.restyles.append(ap)

    def tearDown(self):
        del self.win.toast, self.win.set_appearance

    def test_try_sets_tried_and_borrowed(self):
        from nexus.gui import seasons
        self.assertTrue(self.win.offer_season(date(2027, 2, 12), catalogue=(FIXED,)))
        self.assertFalse(self.win.offer_season(date(2027, 2, 13), catalogue=(FIXED,)))
        text, actions, timeout = self.toasts[0]
        self.assertIn("Showtime", text)
        self.assertEqual([a[0] for a in actions], ["Try it", "Not this time"])
        dict(actions)["Try it"]()
        block = self.win.prefs.events
        self.assertTrue(block['by_key']['showtime']['tried'])
        self.assertEqual(block['borrowed']['key'], 'showtime')
        self.assertEqual(seasons.look_part(self.restyles[0]), seasons.season_look(FIXED))
        self.assertIsNone(self.win.prefs.season['restore'])     # Festive's view is untouched



class Packaging(unittest.TestCase):
    ROOT = Path(__file__).resolve().parent.parent

    def test_pyproject_ships_event_files(self):
        """setuptools package-data globs don't recurse: `data/*` misses
        data/events/, so each folder needs its own glob."""
        with open(self.ROOT / 'pyproject.toml', 'rb') as f:
            globs = tomllib.load(f)['tool']['setuptools']['package-data']['nexus']

        def ships(rel):
            parts = rel.split('/')
            return any(len(g.split('/')) == len(parts)
                       and all(fnmatch(p, gp) for p, gp in zip(parts, g.split('/')))
                       for g in globs)
        for path in sorted((self.ROOT / 'nexus' / 'data').rglob('*')):
            if path.is_file() and '__pycache__' not in path.parts:
                rel = path.relative_to(self.ROOT / 'nexus').as_posix()
                self.assertTrue(ships(rel), rel)
        self.assertTrue(ships('data/events/festive.toml'))

    def test_the_bundled_folder_is_events_bundled(self):
        self.assertEqual(events.BUNDLED, self.ROOT / 'nexus' / 'data' / 'events')
        self.assertTrue(any(e.key == 'festive' for e in events.bundled()))


class Fields(unittest.TestCase):
    """w-238: priority, free and font on an event file."""

    def test_defaults(self):
        ev = one(event_toml())
        self.assertEqual((ev.priority, ev.free, ev.font), (0, False, None))

    def test_values_read(self):
        ev = one(event_toml(extra='priority = 1\nfree = true\nfont = "grenze-gotisch"'))
        self.assertEqual((ev.priority, ev.free, ev.font), (1, True, 'grenze-gotisch'))
        self.assertEqual(one(event_toml(extra='priority = 9')).priority, 9)

    def test_bad_values_fall_back_with_a_log_line(self):
        for bad, attr, want in (('priority = 10', 'priority', 0), ('priority = -1', 'priority', 0),
                                ('priority = "1"', 'priority', 0), ('priority = true', 'priority', 0),
                                ('priority = 1.5', 'priority', 0), ('free = "yes"', 'free', False),
                                ('free = 1', 'free', False), ('font = "Grenze Gotisch"', 'font', None),
                                ('font = 3', 'font', None), ('font = "../x"', 'font', None)):
            with self.assertLogs('nexus.events', 'WARNING') as logs:
                ev = one(event_toml(extra=bad))
            self.assertEqual(getattr(ev, attr), want, bad)
            self.assertIn('e.toml', logs.output[0])

    def test_by_priority_is_stable_high_first(self):
        a = events.Event('a', "A", (1, 1), (1, 2), FIXED.looks)
        b = events.Event('b', "B", (1, 1), (1, 2), FIXED.looks, priority=1)
        c = events.Event('c', "C", (1, 1), (1, 2), FIXED.looks)
        d = events.Event('d', "D", (1, 1), (1, 2), FIXED.looks, priority=1)
        self.assertEqual([e.key for e in events.by_priority((a, b, c, d))], ['b', 'd', 'a', 'c'])
        self.assertEqual(events.by_priority(()), ())


class NewKnobs(unittest.TestCase):
    """w-238: the Vespers values grow existing knobs; two new knobs."""

    def test_existing_knobs_grow(self):
        for k, v in (('background', 'stone'), ('cover_screen', 'crack'), ('theatre_bg', 'nave'),
                     ('logo', 'drip')):
            self.assertIn(v, events.KNOBS[k][1], k)
        self.assertEqual(events.KNOBS['background'][1][:5], ('none', 'snow', 'grain', 'dots', 'tint'))

    def test_new_knobs(self):
        self.assertEqual(events.KNOBS['widget_art'],
                         ('sleeve', ('sleeve', 'plaque', 'crown', 'player')))
        self.assertEqual(events.KNOBS['play_style'], ('plain', ('plain', 'drip')))
        self.assertEqual(events.KNOBS['play_ticket'], (False, (False, True)))   # unchanged

    def test_file_values_resolve(self):
        ev = one(event_toml(extra='[knobs]\nbackground = "stone"\ncover_screen = "crack"\n'
                                  'theatre_bg = "nave"\nlogo = "drip"\nwidget_art = "plaque"\n'
                                  'play_style = "drip"'))
        got = events.resolve_knobs(ev, {'play_style': 'plain', 'widget_art': 'crown'})
        self.assertEqual((got['background'], got['cover_screen'], got['theatre_bg'], got['logo'],
                          got['widget_art'], got['play_style']),
                         ('stone', 'crack', 'nave', 'drip', 'plaque', 'plain'))


THEN = {'key': 'festive', 'window': 2026, 'restore': OWN, 'applied': LOOK}
VESP = {'theme': 'vespers', 'accent': '#dc4851'}


class Nested(unittest.TestCase):
    """w-238: a borrow over a borrow keeps the one under it as `then`."""

    def test_then_kept_one_level(self):
        b = {'key': 'vespers', 'window': 2026, 'restore': LOOK, 'applied': VESP,
             'then': {**THEN, 'then': {**THEN, 'key': 'deep'}}}
        got = events.clean_events({'borrowed': b, 'by_key': {}}, None)['borrowed']
        self.assertEqual(got['then'], THEN)                  # its own `then` is dropped
        self.assertEqual(got['key'], 'vespers')

    def test_bad_then_is_dropped(self):
        base = {'key': 'vespers', 'window': 2026, 'restore': LOOK, 'applied': VESP}
        for then in ({**THEN, 'key': 'vespers'}, {**THEN, 'applied': None}, 'x',
                     {**THEN, 'window': 'soon'}, {**THEN, 'key': 'BAD KEY'}):
            got = events.clean_events({'borrowed': {**base, 'then': then}, 'by_key': {}}, None)
            self.assertNotIn('then', got['borrowed'], then)

    def test_then_round_trips_the_legacy_view(self):
        """The old `season` view sees the top borrow only; writing it back keeps `then`."""
        b = {'key': 'vespers', 'window': 2026, 'restore': LOOK, 'applied': VESP, 'then': THEN}
        block = events.clean_events({'borrowed': b, 'by_key': {}}, None)
        view = events.legacy_view(block)
        self.assertEqual((view['restore'], view['applied']), (None, None))
        again = events.clean_events(block, view)
        self.assertEqual(again['borrowed'], block['borrowed'])


if __name__ == '__main__':
    unittest.main()
