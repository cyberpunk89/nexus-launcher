"""Advent picks (w-178): the date window, the daily pick, Another pick, the
words, and the widget on Home. Every date is injected (`today` or the payload's
`today`); nothing here reads the clock."""

import unittest
from datetime import date, timedelta
from types import SimpleNamespace
from unittest import mock

import tests.sandbox  # noqa: E402,F401  (HOME -> a temp dir; before any nexus import)

try:
    from test_gui_layout import nx
except ImportError:             # run as tests.<module>
    from tests.test_gui_layout import nx

if nx is not None:
    from PyQt6.QtWidgets import QLabel, QPushButton
    from nexus.gui import advent as A
    from nexus.gui import dashboard as D
    from nexus.gui.widget_spec import SPEC
    from nexus.gui.layouts import dash_preset, PRESET_LABELS

DEC9 = date(2026, 12, 9)


def lib(n=8, played=()):
    """n installed games; `played` are slugs with play time (an unfinished one needs
    facts, so they are plain 'played' here and leave the backlog)."""
    out = []
    for i in range(n):
        g = {'slug': f'g{i}', 'display_name': f'Game {i}', 'launcher': f'/g{i}'}
        if f'g{i}' in played:
            g.update(playtime_minutes=600, last_played='2026-12-08T10:00:00')
        out.append(g)
    return out


class Hub:
    def __init__(self, games, today=DEC9):
        self._games = games
        self.dashboard = SimpleNamespace(feed=SimpleNamespace(data={'today': today.isoformat()}))
        self.actions, self.opened = [], []
        self.on_game_action = lambda a, g: self.actions.append((a, g['slug']))
        self._open_on_play = lambda g: self.opened.append(g['slug'])
        self._tile_clicked = lambda g, m: self.opened.append(g['slug'])

    def _smart_facts(self):
        return {}


class Rules(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if nx is None:
            raise unittest.SkipTest("PyQt6 not available")

    def test_doors_open_only_on_1_to_24_december(self):
        self.assertEqual([A.door_for(date(2026, 12, d)) for d in (1, 9, 24)], [1, 9, 24])
        for d in (date(2026, 11, 30), date(2026, 12, 25), date(2026, 12, 31), date(2027, 1, 1),
                  date(2026, 7, 4)):
            self.assertIsNone(A.door_for(d), d)

    def test_the_pick_is_stable_for_a_day_and_differs_across_days(self):
        slugs = [f'g{i}' for i in range(24)]
        a = A.pick_for(slugs, DEC9)
        self.assertEqual(a, A.pick_for(list(reversed(slugs)), DEC9))      # not the library's order
        days = [A.pick_for(slugs, date(2026, 12, d)) for d in range(1, 25)]
        self.assertEqual(len(set(days)), 24)                              # a different game every door
        small = [A.pick_for(['a', 'b', 'c'], date(2026, 12, d)) for d in range(1, 10)]
        self.assertTrue(all(x != y for x, y in zip(small, small[1:])))    # never twice in a row

    def test_another_pick_moves_to_another_game_and_one_game_has_no_other(self):
        slugs = ['a', 'b', 'c']
        first = A.pick_for(slugs, DEC9)
        second = A.pick_for(slugs, DEC9, after=first)
        self.assertNotEqual(first, second)
        self.assertIn(second, slugs)
        self.assertIsNone(A.pick_for(['a'], DEC9, after='a'))
        self.assertIsNone(A.pick_for([], DEC9))
        self.assertIsNone(A.pick_for(slugs, date(2026, 11, 9)))

    def test_backlog_is_not_started_games_and_leaves_played_ones(self):
        got = A.backlog(lib(4, played={'g1'}), {}, DEC9)
        self.assertEqual(sorted(g['slug'] for g in got), ['g0', 'g2', 'g3'])
        hidden = lib(2)
        hidden[0]['hidden'] = True
        self.assertEqual([g['slug'] for g in A.backlog(hidden, {}, DEC9)], ['g1'])

    def test_unfinished_games_count_with_the_date_given(self):
        g = {'slug': 'u', 'launcher': '/u', 'playtime_minutes': 300, 'last_played': '2026-10-01T10:00:00'}
        facts = {'u': {'length': {'main': 20}}}
        self.assertEqual([x['slug'] for x in A.backlog([g], facts, DEC9)], ['u'])
        # a day after the last play it was not "idle" yet: the date decides, not the clock
        self.assertEqual(A.backlog([g], facts, date(2026, 10, 2)), [])

    def test_words(self):
        self.assertEqual(A.kicker_text(9), "DOOR 9 · TODAY")
        self.assertEqual(A.tomorrow_text(9),
                         "Nothing left in your backlog to pick from. Door 10 opens tomorrow.")
        self.assertEqual(A.tomorrow_text(24), "Nothing left in your backlog to pick from.")


class WidgetCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if nx is None:
            raise unittest.SkipTest("PyQt6 not available")

    def make(self, hub, size='wide'):
        w = D.DASH_WIDGETS['advent']()
        self.addCleanup(w.deleteLater)
        w.size_, w.options = size, {}
        w.bind(hub)
        w.fill(hub)
        return w

    @staticmethod
    def texts(w):
        return [lab.text() for lab in w.findChildren(QLabel) if not lab.isHidden()]

    @staticmethod
    def button(w, text):
        return next((b for b in w.findChildren(QPushButton) if b.text() == text and not b.isHidden()), None)

    def title(self, w):
        return [t for t in self.texts(w) if t.startswith("Game ")][-1]   # a cleared label waits for deleteLater


class Registry(WidgetCase):
    def test_it_is_a_hidden_wide_widget_that_is_not_on_any_default_home(self):
        spec = SPEC['advent']
        self.assertTrue(spec.hidden)
        self.assertEqual((spec.sizes, spec.default), (('wide', 'full'), 'wide'))
        self.assertIn('advent', D.DASH_WIDGETS)
        for key in PRESET_LABELS:
            ids = [i['id'] for i in dash_preset(key) if not i['hidden']]
            self.assertNotIn('advent', ids, key)
        shown = [k for k, _s, _d, hidden in D.DASH_KINDS if not hidden]
        self.assertNotIn('advent', shown)


class OnHome(WidgetCase):
    def test_shows_todays_door_and_pick(self):
        hub = Hub(lib())
        w = self.make(hub)
        t = self.texts(w)
        self.assertIn("DOOR 9 · TODAY", t)
        self.assertIn("From your backlog · never started", t)
        self.assertTrue(w.has_content(hub))
        grid = w.findChild(A.DoorGrid)
        self.assertEqual([grid.state(n) for n in (1, 8, 9, 10, 24)],
                         ['opened', 'opened', 'today', 'closed', 'closed'])

    def test_same_game_all_day_and_after_a_refill(self):
        hub = Hub(lib())
        w = self.make(hub)
        first = self.title(w)
        w.fill(hub)
        self.assertEqual(self.title(w), first)
        self.assertEqual(self.title(self.make(Hub(lib()))), first)       # a restart too

    def test_another_day_another_game(self):
        names = {self.title(self.make(Hub(lib(), date(2026, 12, d)))) for d in (9, 10, 11)}
        self.assertEqual(len(names), 3)

    def test_another_pick_moves_and_lasts_the_day_then_resets(self):
        hub = Hub(lib())
        w = self.make(hub)
        first = self.title(w)
        self.button(w, "Another pick").click()
        second = self.title(w)
        self.assertNotEqual(first, second)
        w.fill(hub)
        self.assertEqual(self.title(w), second)
        hub.dashboard.feed.data = {'today': (DEC9 + timedelta(days=1)).isoformat()}
        w.fill(hub)
        slugs = [g['slug'] for g in hub._games]
        self.assertEqual(self.title(w), "Game " + A.pick_for(slugs, DEC9 + timedelta(days=1))[1:])
        self.assertIn("DOOR 10 · TODAY", self.texts(w))

    def test_a_game_you_start_stays_todays_pick(self):
        games = lib()
        hub = Hub(games)
        w = self.make(hub)
        first = self.title(w)
        mine = next(g for g in games if g['display_name'] == first)
        mine.update(playtime_minutes=90, last_played='2026-12-09T09:00:00')   # played: leaves the backlog
        w.fill(hub)
        self.assertEqual(self.title(w), first)
        self.assertIn("From your backlog · started, not finished", self.texts(w))

    def test_a_single_game_has_no_another_pick(self):
        w = self.make(Hub(lib(1)))
        self.assertIsNone(self.button(w, "Another pick"))
        self.assertIsNotNone(self.button(w, "Play"))

    def test_play_goes_through_the_normal_play_path(self):
        hub = Hub(lib())
        w = self.make(hub)
        slug = next(g['slug'] for g in hub._games if g['display_name'] == self.title(w))
        self.button(w, "Play").click()
        self.assertEqual(hub.actions, [('launch', slug)])

    def test_empty_backlog_is_kind(self):
        hub = Hub(lib(3, played={'g0', 'g1', 'g2'}))
        w = self.make(hub)
        self.assertIn("Nothing left in your backlog to pick from. Door 10 opens tomorrow.",
                      self.texts(w))
        self.assertIsNone(self.button(w, "Play"))
        self.assertTrue(w.has_content(hub))              # the card stays, saying so

    def test_hides_itself_outside_1_to_24_december(self):
        for d in (date(2026, 11, 30), date(2026, 12, 25), date(2027, 6, 1)):
            hub = Hub(lib(), d)
            w = self.make(hub)
            self.assertFalse(w.has_content(hub), d)
        hub = Hub(lib(), date(2026, 12, 24))
        self.assertTrue(self.make(hub).has_content(hub))

    def test_while_customising_out_of_season_it_says_when_it_is_back(self):
        hub = Hub(lib(), date(2026, 7, 4))
        w = self.make(hub)
        self.assertIn(A.OUT_OF_SEASON, self.texts(w))
        self.assertTrue(A.OUT_OF_SEASON.startswith("Back on 1 December"))

    def test_without_a_payload_the_injected_clock_decides(self):
        hub = Hub(lib())
        hub.dashboard.feed.data = None
        with mock.patch.object(A.home_feed, 'today', return_value=date(2026, 12, 3)):
            w = self.make(hub)
        self.assertIn("DOOR 3 · TODAY", self.texts(w))


if __name__ == '__main__':
    unittest.main()
