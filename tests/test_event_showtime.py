"""The Showtime event file (w-199): it parses, its themes and Looks register and
read well, its knobs resolve, and the [jp] strings (kicker, resume) show only
while the event is worn and jp_accents is on."""

import tempfile
import unittest
from datetime import date
from pathlib import Path

import tests.sandbox  # noqa: E402,F401  (HOME -> a temp dir; before any nexus import)

try:
    from test_gui_layout import nx
    from test_events import event_toml, write_events
except ImportError:             # run as tests.<module>
    from tests.test_gui_layout import nx
    from tests.test_events import event_toml, write_events

from nexus import events  # noqa: E402
from nexus.gui import seasons, theme  # noqa: E402


def showtime() -> events.Event:
    return next(e for e in events.bundled() if e.key == 'showtime')


class File(unittest.TestCase):
    def test_parses(self):
        ev = showtime()
        self.assertEqual((ev.name, ev.game), ("Showtime", "Stranger Than Heaven"))
        self.assertEqual((ev.start, ev.end, ev.release),
                         (date(2027, 1, 1), date(2027, 1, 29), date(2027, 1, 15)))
        self.assertEqual(ev.appid, 4260840)
        self.assertEqual([lk['key'] for lk in ev.looks], ['showroom', 'poster'])
        self.assertEqual([t['key'] for t in ev.themes], ['showroom', 'poster'])
        self.assertIn('{game}', ev.offer)
        self.assertEqual(ev.jp, {'kicker': "ショータイム", 'resume': "つづきから"})

    def test_opens_on_new_years_day_over_festive(self):
        """Festive runs until 6 January: Showtime is the one on from the 1st,
        and is offered to someone wearing Festive."""
        cat = events.bundled()
        for day, want in ((date(2026, 12, 31), 'festive'), (date(2027, 1, 1), 'showtime'),
                          (date(2027, 1, 6), 'showtime'), (date(2027, 1, 29), 'showtime')):
            self.assertEqual(seasons.current(day, cat).key, want, day)
        self.assertIsNone(seasons.current(date(2027, 1, 30), cat))
        festive = next(e for e in cat if e.key == 'festive')
        own = nx.APPEARANCE_DEFAULT
        block = seasons.after_try(events.clean_events(None), own, festive, date(2026, 12, 20))
        worn = {**own, **seasons.season_look(festive)}
        self.assertNotEqual(getattr(seasons.should_offer(block, worn, date(2026, 12, 31), cat),
                                    'key', None), 'showtime')
        self.assertEqual(seasons.should_offer(block, worn, date(2027, 1, 1), cat).key, 'showtime')
        block = seasons.after_try(block, worn, showtime(), date(2027, 1, 1))
        out, ap, back = seasons.settle(block, {**own, **seasons.season_look(showtime())},
                                       date(2027, 1, 30), cat)
        self.assertTrue(back)                                   # both over: the own look
        self.assertEqual(seasons.look_part(ap), seasons.look_part(own))
        self.assertIsNone(out['borrowed'])

    def test_knobs_resolve(self):
        k = events.resolve_knobs(showtime(), {})
        self.assertEqual((k['background'], k['background_strength'], k['cover_screen']),
                         ('grain', 'subtle', 'subtle'))
        self.assertEqual((k['home_widget'], k['theatre_bg'], k['logo']),
                         ('countdown', 'record', 'vertical'))
        self.assertTrue(k['play_ticket'] and k['jp_accents'])
        self.assertFalse(k['sounds'] or k['confetti'])

    def test_the_light_look_wears_the_seal(self):
        self.assertEqual(events.resolve_knobs(showtime(), {}, 'showroom')['logo'], 'vertical')
        self.assertEqual(events.resolve_knobs(showtime(), {}, 'poster')['logo'], 'seal')

    def test_the_tour(self):
        ev = showtime()
        self.assertEqual([(s['place'], s['year']) for s in ev.stops],
                         [("Kokura", 1915), ("Kure", 1929), ("Osaka", 1943), ("Atami", 1951),
                          ("Tokyo", 1965)])
        nights = [events.stop_on(ev, date(2027, 1, d)) for d in range(1, 30)]
        self.assertEqual(nights, sorted(nights))
        self.assertTrue(all(nights.count(i) in (5, 6) for i in range(5)))

    def test_themes_and_looks_register_and_read_well(self):
        for key, kind in (('showroom', 'dark'), ('poster', 'light')):
            self.assertIn(key, nx.THEMES)
            self.assertIn(key, nx.PRESETS)
            self.assertEqual(theme.EVENT_LOOKS[key], 'showtime')
            nx.apply_appearance({**nx.PRESETS[key][1]})
            self.addCleanup(nx.apply_appearance, nx.APPEARANCE_DEFAULT)
            self.assertEqual(nx.is_light(), kind == 'light')
            for bg in ('bg', 'surface', 'surface_solid'):
                self.assertGreaterEqual(nx.contrast(nx.P['text'], nx.P[bg]), 4.5, (key, bg))
            self.assertGreaterEqual(nx.contrast(nx.P['muted'], nx.P['surface']), 3.0, key)
            self.assertGreaterEqual(nx.contrast(nx.P['on_accent'], nx.P['accent']), 3.0, key)
            self.assertGreaterEqual(nx.contrast(nx.P['accent'], nx.P['bg']), 3.0, key)


def parse(extra):
    with tempfile.TemporaryDirectory() as d:
        cat = events.catalogue(write_events(Path(d), {'e.toml': event_toml(extra=extra)}))
    return cat[0]


class JpTable(unittest.TestCase):
    def test_valid(self):
        self.assertEqual(parse('[jp]\nkicker = "ショー"\nresume = "つづき"\n').jp,
                         {'kicker': "ショー", 'resume': "つづき"})
        self.assertEqual(parse('').jp, {})

    def test_junk_is_ignored_with_a_log_line(self):
        # extra goes before [[looks]]: a table here keeps the file valid
        with self.assertLogs('nexus.events', 'WARNING') as logs:
            ev = parse('[jp]\nkicker = 5\nresume = "<b>x</b>"\nmystery = "ショー"\n'
                       'other = ""\n')
        self.assertEqual(ev.jp, {})
        self.assertEqual(len(logs.output), 4)
        with self.assertLogs('nexus.events', 'WARNING'):
            self.assertEqual(parse('jp = 3\n').jp, {})
        with self.assertLogs('nexus.events', 'WARNING'):
            self.assertEqual(parse('[jp]\nkicker = "' + "あ" * 30 + '"\n').jp, {})

    def test_a_good_key_survives_a_bad_one(self):
        with self.assertLogs('nexus.events', 'WARNING'):
            self.assertEqual(parse('[jp]\nkicker = "ショー"\nresume = 7\n').jp,
                             {'kicker': "ショー"})


class Drawn(unittest.TestCase):
    def tearDown(self):
        theme.EVENT['jp'] = {}

    def row(self):
        r = nx.ShelfRow("Continue", 150)
        r.mark_resume()
        return r

    def test_resume_kicker_only_while_on(self):
        r = self.row()
        self.assertIsNone(r.kicker)          # nothing worn: nothing built
        theme.EVENT['jp'] = dict(showtime().jp)
        r.sync_kicker()
        self.assertEqual(r.kicker.text(), "つづきから")
        self.assertFalse(r.kicker.isHidden())
        self.assertEqual(r.name_label.text(), "Continue")        # the heading is unchanged
        theme.EVENT['jp'] = {}               # event off or jp_accents off
        r.sync_kicker()
        self.assertTrue(r.kicker.isHidden())
        self.assertIsNone(self.row().kicker)  # a new row starts without it

    def test_a_row_not_marked_never_shows_it(self):
        theme.EVENT['jp'] = dict(showtime().jp)
        r = nx.ShelfRow("RPG", 150)
        r.sync_kicker()
        self.assertIsNone(r.kicker)

    def test_jp_text_follows_the_event_dict(self):
        self.assertEqual(theme.jp_text('kicker'), '')
        theme.EVENT['jp'] = dict(showtime().jp)
        self.assertEqual(theme.jp_text('kicker'), "ショータイム")


if __name__ == '__main__':
    unittest.main()
