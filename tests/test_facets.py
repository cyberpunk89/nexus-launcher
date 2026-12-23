"""The Library's filter engine (nexus/facets.py, w-266): any of the values in
a group, every group; the counts of each value with the other groups applied;
suggestions; the headings of a sorted grid; a filter saved as shelf rules."""

import sys
import time
import unittest
from datetime import datetime, timedelta
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
import tests.sandbox  # noqa: E402,F401  (HOME -> a temp dir; before any nexus import)
from nexus import categories, facets, smart  # noqa: E402

NOW = datetime(2026, 10, 28, 12, 0)


def game(slug, minutes=0, days_ago=None, **kw):
    return {'slug': slug, 'display_name': slug.title(), 'playtime_minutes': minutes,
            'last_played': (NOW - timedelta(days=days_ago)).isoformat(timespec='seconds')
            if days_ago is not None else None, 'installed': True, 'source': 'steam', **kw}


def fact(main=None, genres=(), modes=('single',), **kw):
    return {'length': {'main': main} if main else None, 'genres': list(genres),
            'modes': list(modes), **kw}


GAMES = [
    game('alpha', 300, 2, favorite=True, protondb='gold'),
    game('beta', 60, 20, source='gog', collections=['Couch']),
    game('gamma', 3000, 200, protondb='platinum', update_pending=True),
    game('delta', source='gog', friends=['1']),
    game('echo', hidden=True),
    game('foxtrot', 10, 3, source='heroic', dup_of='alpha'),
    game('golf', launch_options='-x'),
]
FACTS = {
    'alpha': fact(10, ['RPG'], ['single', 'coop'], year=2021, metacritic=91),
    'beta': fact(4, ['RPG', 'Indie'], ['coop'], year=2015, igdbRating=84.6),
    'gamma': fact(50, ['Strategy'], year=1975, metacritic=55),
    'delta': fact(None, ['Indie'], ['online'], year=2024),
    'echo': fact(3, ['RPG'], year=2020),
    'foxtrot': fact(10, ['RPG'], ['single', 'coop'], year=2021),
}


def shown(state, games=GAMES, **kw):
    return [g['slug'] for g in facets.apply(games, FACTS, state, NOW, **kw)]


def counts(state, **kw):
    return facets.counts(GAMES, FACTS, state, NOW, **kw)


class Apply(unittest.TestCase):
    def test_nothing_chosen_leaves_out_hidden_games_and_copies(self):
        for state in ({}, None, {'genre': []}):
            self.assertEqual(shown(state), ['alpha', 'beta', 'gamma', 'delta', 'golf'])

    def test_any_value_in_a_group_and_every_group(self):
        self.assertEqual(shown({'genre': ['RPG', 'Strategy']}), ['alpha', 'beta', 'gamma'])
        self.assertEqual(shown({'genre': ['RPG', 'Strategy'], 'mode': ['coop']}),
                         ['alpha', 'beta'])
        self.assertEqual(shown({'genre': ['RPG'], 'mode': ['coop'], 'store': ['gog']}), ['beta'])

    def test_each_group(self):
        for state, want in (
                ({'played': ['week']}, ['alpha']), ({'played': ['month']}, ['beta']),
                ({'played': ['earlier']}, ['gamma']), ({'played': ['never']}, ['delta', 'golf']),
                ({'progress': ['playing']}, ['alpha', 'beta']),
                ({'progress': ['finished']}, ['gamma']),
                ({'length': ['5', 'more']}, ['beta', 'gamma']),
                ({'released': ['2020']}, ['alpha', 'delta']), ({'released': ['old']}, ['gamma']),
                ({'score': ['90', '80']}, ['alpha', 'beta']), ({'score': ['low']}, ['gamma']),
                ({'score': ['none']}, ['delta', 'golf']), ({'protondb': ['gold']}, ['alpha']),
                ({'yours': ['favorite', 'col:Couch']}, ['alpha', 'beta']),
                ({'yours': ['friends']}, ['delta'])):
            self.assertEqual(shown(state), want, state)

    def test_show(self):
        self.assertEqual(shown({'show': ['hidden']}), ['echo'])
        self.assertEqual(shown({'show': ['copies']}), ['foxtrot'])
        self.assertEqual(shown({'show': ['update', 'options']}), ['gamma', 'golf'])
        self.assertEqual(shown({'show': ['hidden'], 'genre': ['Strategy']}), [])

    def test_play_time_without_a_date_is_not_never_played(self):
        g = game('x', 500)
        self.assertEqual(shown({'played': ['never']}, [g]), [])
        self.assertEqual(shown({'played': ['earlier']}, [g]), ['x'])

    def test_a_group_this_system_does_not_offer_never_filters(self):
        state = {'protondb': ['platinum']}
        self.assertEqual(shown(state), ['gamma'])
        self.assertEqual(len(shown(state, linux=False)), 5)
        p = facets.panel(GAMES, FACTS, state, NOW, linux=False)
        self.assertEqual((p['shown'], p['total']), (5, 5))
        self.assertNotIn('protondb', [g['key'] for g in p['groups']])


class Counts(unittest.TestCase):
    def test_a_count_is_what_the_grid_would_hold(self):
        """The promise of the numbers, for every value of several states."""
        for state in ({}, {'genre': ['RPG']}, {'genre': ['RPG'], 'mode': ['coop']},
                      {'played': ['week', 'never'], 'store': ['steam']}, {'show': ['hidden']},
                      {'genre': ['Strategy'], 'mode': ['coop']}):
            for key, vals in counts(state).items():
                for v, n in vals.items():
                    self.assertEqual(n, len(shown({**state, key: [v]})), (state, key, v))

    def test_own_group_does_not_narrow_itself(self):
        self.assertEqual(counts({'genre': ['Strategy']})['genre'],
                         {'RPG': 2, 'Indie': 2, 'Strategy': 1})
        self.assertEqual(counts({'genre': ['Strategy']})['mode']['coop'], 0)

    def test_values_no_shown_game_has_are_left_out(self):
        got = counts({})
        self.assertNotIn('heroic', got['store'])            # only the copy is Heroic's
        self.assertEqual(list(got['store']), ['steam', 'gog'])
        self.assertEqual(got['show'], {'hidden': 1, 'copies': 1, 'update': 1, 'options': 1})

    def test_a_chosen_value_stays_listed(self):
        self.assertEqual(counts({'yours': ['col:Gone']})['yours']['col:Gone'], 0)

    def test_listed_order(self):
        got = counts({})
        self.assertEqual(list(got['released']), ['2020', '2010', 'old'])
        self.assertEqual(list(got['yours']), ['favorite', 'col:Couch', 'friends'])
        self.assertEqual(list(got['played']), ['week', 'month', 'earlier', 'never'])

    def test_panel(self):
        p = facets.panel(GAMES, FACTS, {'mode': ['coop']}, NOW)
        self.assertEqual((p['shown'], p['total']), (2, 5))
        self.assertEqual([g['label'] for g in p['groups']], [t for _k, t in facets.GROUPS])
        genre = next(g for g in p['groups'] if g['key'] == 'genre')
        self.assertEqual(genre['values'][0], ('RPG', "RPG", 2))
        for _k, _v, text, n in p['quick']:
            self.assertTrue(text and n)

    def test_no_repack_wording(self):
        p = facets.panel([*GAMES, game('own', source='nexus')], FACTS, {}, NOW)
        words = [t for g in p['groups'] for _v, t, _n in g['values']] + [q[2] for q in p['quick']]
        self.assertIn("Not from a store", words)
        self.assertNotIn('repack', ' '.join(words).lower())

    def test_3000_games_in_time(self):
        games = [game(f'g{i}', i % 900, i % 400 if i % 3 else None, favorite=not i % 9,
                      collections=['A'] if not i % 7 else []) for i in range(3000)]
        facts = {g['slug']: fact(i % 60, smart.NEXUS_GENRES[i % 9:i % 9 + 2], ['single', 'coop'],
                                 year=1990 + i % 36, metacritic=50 + i % 50)
                 for i, g in enumerate(games)}
        best = min(self._timed(games, facts) for _ in range(5))
        self.assertLess(best, 0.25)             # 50 ms on a desktop; a CI machine is slower

    def _timed(self, games, facts):
        t = time.perf_counter()
        facets.panel(games, facts, {'genre': ['RPG', 'Indie'], 'played': ['never']}, NOW)
        return time.perf_counter() - t


class Suggest(unittest.TestCase):
    def test_the_nearest_to_half_first(self):
        got = facets.suggest(GAMES, FACTS, now=NOW)
        self.assertLessEqual(len(got), 6)
        sizes = [min(n, 5 - n) for _k, _v, n in got]
        self.assertEqual(sizes, sorted(sizes, reverse=True))
        self.assertTrue(all(0 < n < 5 for _k, _v, n in got))
        for key in {k for k, _v, _n in got}:
            self.assertLessEqual(sum(k == key for k, _v, _n in got), 2)

    def test_not_from_a_chosen_group(self):
        got = facets.suggest(GAMES, FACTS, now=NOW, state={'genre': ['RPG']})
        self.assertNotIn('genre', [k for k, _v, _n in got])

    def test_nothing_to_split(self):
        self.assertEqual(facets.suggest([], {}, now=NOW), [])
        self.assertEqual(facets.suggest(GAMES[:1], FACTS, now=NOW), [])


class State(unittest.TestCase):
    def test_clean_drops_junk(self):
        self.assertEqual(facets.clean({
            'genre': ['RPG', 'RPG', 'Nope', 7], 'mode': 'coop', 'released': ['2010', '2011', 'x'],
            'yours': ['col:Couch', 'col:', 'favorite'], 'show': ['hidden', 'plain'],
            'length': [], 'bogus': ['x']}),
            {'genre': ['RPG'], 'released': ['2010'], 'yours': ['col:Couch', 'favorite'],
             'show': ['hidden']})
        for junk in (None, [], 'x', 3):
            self.assertEqual(facets.clean(junk), {})

    def test_toggle(self):
        a = facets.toggle({}, 'genre', 'RPG')
        b = facets.toggle(a, 'genre', 'Indie')
        self.assertEqual((a, b), ({'genre': ['RPG']}, {'genre': ['RPG', 'Indie']}))
        self.assertEqual(facets.toggle(a, 'genre', 'RPG'), {})


class Rules(unittest.TestCase):
    def test_a_shelf_holds_the_same_games(self):
        plain = facets.apply(GAMES, FACTS, {}, NOW)
        for state in ({'genre': ['RPG']}, {'genre': ['RPG', 'Strategy'], 'mode': ['coop']},
                      {'played': ['never']}, {'played': ['week', 'never']},
                      {'progress': ['finished']}, {'store': ['gog']}, {'length': ['5', 'more']},
                      {'released': ['2020', 'old']}, {'score': ['90', 'none']},
                      {'protondb': ['gold']}, {'yours': ['favorite']},
                      {'yours': ['col:Couch', 'friends']}):
            shelf = smart.clean_shelf({'id': 'a', 'name': 'x', 'rules': facets.to_rules(state)})
            self.assertEqual({g['slug'] for g in smart.user_games(shelf, plain, FACTS, NOW)},
                             set(shown(state)), state)
            self.assertNotIn('…', smart.describe(shelf))

    def test_every_group_fits_a_shelf(self):
        full = {k: list(counts({})[k])[:2] for k in facets.KEYS}
        rules = facets.to_rules(full)
        self.assertEqual(len(rules), len(facets.KEYS) - 1)          # not `show`
        self.assertEqual(smart.clean_shelf({'id': 'a', 'rules': rules})['rules'], rules)

    def test_one_value_is_a_rule_older_versions_read(self):
        self.assertEqual(facets.to_rules({'genre': ['RPG'], 'mode': ['coop'], 'show': ['hidden']}),
                         [{'field': 'mode', 'op': 'has', 'value': 'coop'},
                          {'field': 'genre', 'op': 'is', 'value': 'RPG'}])


class OldFilters(unittest.TestCase):
    """What the Library filtered by before the panel (w-267)."""

    def test_every_old_status_and_chip(self):
        for old, want in {'update': {'show': ['update']}, 'options': {'show': ['options']},
                          'hidden': {'show': ['hidden']}, 'all': {}, 'no-steam': {},
                          'no-heroic': {}, 'steam': {'store': ['steam']},
                          'nexus': {'store': ['nexus']}, 'heroic': {'store': ['heroic']},
                          'epic': {'store': ['epic']}, 'gog': {'store': ['gog']},
                          'favorite': {'yours': ['favorite']}, 'friends': {'yours': ['friends']},
                          'col:Couch': {'yours': ['col:Couch']}, 'genre:RPG': {'genre': ['RPG']},
                          'genre:Bogus': {}, 'smart:continue': {}, 'user:ab12': {},
                          'friends:1:multi': {}, None: {}, 7: {}}.items():
            self.assertEqual(facets.of_key(old), want, old)

    def test_a_rule_with_a_value_is_the_same_games(self):
        for key in facets._RULES:
            games = facets.apply(GAMES, FACTS, {}, NOW)
            self.assertEqual({g['slug'] for g in smart.games_for(key, games, FACTS, NOW)},
                             set(shown(facets.of_key(key))), key)

    def test_from_the_saved_state(self):
        load = facets.from_library_state
        self.assertEqual(load({'sort': 'most', 'status': 'hidden', 'chip': 'steam'}),
                         {'show': ['hidden'], 'store': ['steam']})
        self.assertEqual(load({'status': 'genre:RPG', 'chip': 'favorite'}),
                         {'genre': ['RPG'], 'yours': ['favorite']})
        self.assertEqual(load({'facets': {'mode': ['coop']}, 'status': 'hidden'}),
                         {'mode': ['coop']})                     # moved over once
        for bad in (None, [], {}, {'facets': 3}, {'status': 5, 'chip': []}):
            self.assertEqual(load(bad), {})

    def test_drop_and_words(self):
        state = {'store': ['steam', 'gog'], 'played': ['week']}
        self.assertEqual(facets.drop(state, 'store', 'steam'),
                         {'played': ['week'], 'store': ['gog']})
        self.assertEqual(facets.drop(state, 'genre', 'RPG'), facets.clean(state))
        self.assertEqual(facets.words(state), ["Played this week", "Steam", "GOG"])

    def test_your_collections_in_your_order_empty_ones_too(self):
        got = facets.panel(GAMES, FACTS, {}, NOW, collections=['Weekend', 'Couch'])
        yours = next(g for g in got['groups'] if g['key'] == 'yours')['values']
        self.assertEqual([(v, n) for v, _t, n in yours if v.startswith('col:')],
                         [('col:Weekend', 0), ('col:Couch', 1)])


class Sections(unittest.TestCase):
    def sections(self, order, games=None):
        games = facets.apply(GAMES, FACTS, {}, NOW) if games is None else games
        return facets.sections(order, categories.sort_games(games, order, FACTS), FACTS, NOW)

    def test_played(self):
        self.assertEqual(self.sections('played'), [
            ("This week", "Week", 0), ("This month", "Month", 1), ("Earlier this year", "Year", 2),
            ("Not played yet", "New", 3)])

    def test_facts(self):
        self.assertEqual([s[0] for s in self.sections('release')],
                         ["2024", "2021", "2010s", "Before 1980", "Release date unknown"])
        self.assertEqual([s[:2] for s in self.sections('score')],
                         [("90+", "90+"), ("80s", "80s"), ("Under 70", "<70"), ("No score", "?")])
        self.assertEqual([s[0] for s in self.sections('length')],
                         ["Under 5 h", "5–15 h", "40 h+", "Length unknown"])

    def test_name_is_by_letter(self):
        games = [game('zeta'), game('7 days'), game('Ōkami'), game('omega'), game('[rec]')]
        self.assertEqual(self.sections('name', games),
                         [('#', '#', 0), ('O', 'O', 2), ('Z', 'Z', 4)])

    def test_a_heading_appears_once_in_every_order(self):
        """The sort and the headings read the same facts, awkward games included."""
        games = [*GAMES, game('undated', 900), game('undated2'), game('aaa', 40),
                 game('online', 5, 40), game('Ōkami'), game('【x】'), game('big', disk_bytes=2e11, added_at='2026-10-27T10:00:00'),
                 game('mid', disk_bytes=6e10, added_at='2020-01-01T10:00:00')]
        FACTS_X = {**FACTS, 'online': fact(30, modes=['online'], release='2019-01-02', year=2020)}
        for order, _t in ((v, t) for t, v in categories.SORT_MENU):
            got = facets.sections(order, categories.sort_games(games, order, FACTS_X), FACTS_X, NOW)
            names = [s[0] for s in got]
            self.assertEqual(len(names), len(set(names)), (order, names))
            self.assertEqual(got[0][2], 0)

    def test_empty(self):
        self.assertEqual(facets.sections('played', [], {}, NOW), [])


if __name__ == '__main__':
    unittest.main()
