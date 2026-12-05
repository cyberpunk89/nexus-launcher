"""The shared Customise panel's pure table (w-226): rows only for the knobs
an event lists, one set of labels, values from the resolved knobs."""

import os
import unittest

import tests.sandbox  # noqa: F401  (HOME -> a temp dir; before any nexus import)

from nexus import events  # noqa: E402

FIXTURE = os.path.join(os.path.dirname(__file__), 'fixtures', 'events')


def _panel():
    from nexus.gui import event_panel
    return event_panel


class Rows(unittest.TestCase):
    def setUp(self):
        self.ev = events.catalogue(FIXTURE)[0]
        self.knobs = events.resolve_knobs(self.ev, {})

    def test_only_the_knobs_the_event_lists(self):
        rows = _panel().panel_rows(self.ev, self.knobs)
        self.assertEqual([r.key for r in rows], [k for k in events.KNOBS if k in self.ev.knobs])
        self.assertNotIn('confetti', [r.key for r in rows])        # not in the file
        festive = events.bundled()[0]
        self.assertEqual([r.key for r in _panel().panel_rows(
            festive, events.resolve_knobs(festive, {}))], ['background', 'home_widget'])

    def test_labels_values_and_switches(self):
        rows = {r.key: r for r in _panel().panel_rows(self.ev, self.knobs)}
        self.assertEqual(rows['background'].value, 'grain')
        self.assertEqual(dict(rows['background'].choices)['dots'], "Dots")
        self.assertEqual([v for v, _t in rows['logo'].choices], list(events.KNOBS['logo'][1]))
        self.assertTrue(rows['play_ticket'].switch)
        self.assertIs(rows['play_ticket'].value, True)
        self.assertFalse(rows['logo'].switch)
        self.assertTrue(all(r.title and r.help for r in rows.values()))

    def test_every_knob_has_a_label(self):
        self.assertEqual(set(_panel().LABELS), set(events.KNOBS))

    def test_strength_follows_the_background(self):
        on = {r.key: r for r in _panel().panel_rows(self.ev, self.knobs)}
        self.assertTrue(on['background_strength'].enabled)
        off = {r.key: r for r in _panel().panel_rows(self.ev, {**self.knobs,
                                                              'background': 'none'})}
        self.assertFalse(off['background_strength'].enabled)

    def test_what_it_changes_names_looks_and_active_knobs(self):
        text = _panel().what_it_changes(self.ev, self.knobs)
        self.assertIn("Looks: Showroom, Poster", text)
        self.assertIn("Background: Grain", text)
        self.assertNotIn("Logo", _panel().what_it_changes(self.ev, {**self.knobs,
                                                                    'logo': 'default'}))


if __name__ == '__main__':
    unittest.main()
