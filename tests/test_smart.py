"""Smart shelves (nexus/smart.py): every rule with a fake play history and
facts index, the 3-game minimum, the 6-shelf cap, hidden shelves, the top
genres, Linux-only rules and the filter keys."""

import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
import tests.sandbox  # noqa: E402,F401  (HOME -> a temp dir; before any nexus import)
from nexus import smart  # noqa: E402

NOW = datetime(2026, 10, 28, 12, 0)


def game(slug, minutes=0, days_ago=None, **kw):
    g = {'slug': slug, 'display_name': slug.title(), 'playtime_minutes': minutes,
         'last_played': (NOW - timedelta(days=days_ago)).isoformat(timespec='seconds')
         if days_ago is not None else None, 'installed': True}
    g.update(kw)
    return g


def fact(main=None, genres=(), modes=('single',), status='released'):
    return {'length': {'main': main} if main else None, 'genres': list(genres),
            'modes': list(modes), 'status': status}


def keys(shelves):
    return [s['key'] for s in shelves]


def slugs(games):
    return [g['slug'] for g in games]


class Rules(unittest.TestCase):
    def match(self, key, games, facts=None, linux=True):
        return slugs(smart.games_for(key, games, facts or {}, NOW, linux))

    def test_continue_playing_needs_no_facts(self):
        games = [game('a', 120, 2), game('b', 60, 20), game('c', 30, 13)]
        self.assertEqual(self.match('smart:continue', games), ['a', 'c'])

    def test_continue_playing_skips_a_game_near_its_end(self):
        games = [game('a', 9 * 60, 1), game('b', 60, 1)]
        facts = {'a': fact(main=10), 'b': fact(main=10)}
        self.assertEqual(self.match('smart:continue', games, facts), ['b'])

    def test_unfinished(self):
        games = [game('a', 120, 40), game('b', 30, 40), game('c', 120, 5),
                 game('d', 9 * 60, 40), game('e', 120, 40)]
        facts = {s: fact(main=10) for s in 'abcd'}           # e: no length known
        self.assertEqual(self.match('smart:unfinished', games, facts), ['a'])

    def test_length_rules_skip_online_only_games(self):
        games = [game('mp', 120, 40)]
        facts = {'mp': fact(main=10, modes=('online',))}
        self.assertEqual(self.match('smart:unfinished', games, facts), [])
        self.assertEqual(self.match('smart:short', games, facts), [])
        self.assertIsNone(smart.main_hours(facts['mp']))

    def test_almost_done_is_ordered_by_progress(self):
        games = [game('a', 8 * 60, 3), game('b', int(9.5 * 60), 50), game('c', 11 * 60, 1)]
        facts = {s: fact(main=10) for s in 'abc'}
        self.assertEqual(self.match('smart:almost', games, facts), ['b', 'a'])

    def test_never_played(self):
        games = [game('a', added_at='2026-10-01'), game('b', 10, 3),
                 game('c', added_at='2026-10-20')]
        self.assertEqual(self.match('smart:never', games), ['c', 'a'])

    def test_short_games_shortest_first(self):
        games = [game('a'), game('b'), game('c')]
        facts = {'a': fact(main=4), 'b': fact(main=2.5), 'c': fact(main=6)}
        self.assertEqual(self.match('smart:short', games, facts), ['b', 'a'])

    def test_coop_and_early_access(self):
        games = [game('a'), game('b'), game('c')]
        facts = {'a': fact(modes=('single', 'coop')), 'b': fact(status='early_access'),
                 'c': fact()}
        self.assertEqual(self.match('smart:coop', games, facts), ['a'])
        self.assertEqual(self.match('smart:early', games, facts), ['b'])

    def test_runs_great_on_linux_only_on_linux(self):
        games = [game('a', protondb='platinum'), game('b', protondb='gold')]
        self.assertEqual(self.match('smart:linux', games), ['a'])
        self.assertEqual(self.match('smart:linux', games, linux=False), [])
        self.assertNotIn('smart:linux', smart.rule_keys(linux=False))

    def test_owned_not_installed_rule(self):
        games = [game('a', 60, 1), game('b', 30, installed=False),
                 game('c', 600, installed=False), game('d', installed=False, installing={'done': 1})]
        self.assertEqual(self.match('smart:owned', games), ['d', 'c', 'b'])   # downloading, then most played
        self.assertEqual(smart.label('smart:owned'), "Owned, not installed")
        self.assertIn('owned', smart.WIDGET_RULES)
        self.assertEqual(self.match('smart:owned', [game('a')]), [])

    def test_genre(self):
        games = [game('a'), game('b')]
        facts = {'a': fact(genres=('RPG', 'Action')), 'b': fact(genres=('Action',))}
        self.assertEqual(self.match('genre:RPG', games, facts), ['a'])

    def test_bad_values_dont_raise(self):
        games = [{'slug': 'x', 'last_played': 'garbage', 'playtime_minutes': None}]
        facts = {'x': {'length': {'main': 'n/a'}, 'modes': None}}
        for key in smart.rule_keys():
            smart.games_for(key, games, facts, NOW)

    def test_timezone_aware_last_played(self):
        g = game('a', 60)
        g['last_played'] = (NOW - timedelta(days=1)).astimezone().isoformat()
        self.assertEqual(self.match('smart:continue', [g]), ['a'])


class Shelves(unittest.TestCase):
    def test_three_games_minimum(self):
        two = [game('a', 60, 1), game('b', 60, 2)]
        self.assertEqual(smart.shelves(two, {}, now=NOW), [])
        three = two + [game('c', 60, 3)]
        self.assertEqual(keys(smart.shelves(three, {}, now=NOW)), ['smart:continue'])

    def test_first_run_without_facts_shows_play_history_shelves(self):
        games = [game(f'p{i}', 60, i) for i in range(3)] + [game(f'n{i}') for i in range(3)]
        got = smart.shelves(games, {}, now=NOW)
        self.assertEqual(keys(got), ['smart:continue', 'smart:never'])
        self.assertEqual(got[0]['title'], "Continue playing")
        self.assertTrue(got[0]['tip'])

    def test_at_most_six_in_priority_order(self):
        games, facts = [], {}
        for i in range(3):
            for slug, g, f in (
                    (f'c{i}', game(f'c{i}', 60, 1), fact(main=50, genres=('RPG',))),
                    (f'u{i}', game(f'u{i}', 120, 60), fact(main=50, genres=('RPG',))),
                    (f'a{i}', game(f'a{i}', 9 * 60, 60), fact(main=10, genres=('Action',))),
                    (f'n{i}', game(f'n{i}'), fact(main=3, genres=('Indie',),
                                                  modes=('single', 'coop'),
                                                  status='early_access'))):
                games.append(g)
                facts[slug] = f
        got = keys(smart.shelves(games, facts, now=NOW))
        self.assertEqual(len(got), smart.MAX_SHELVES)
        self.assertEqual(got, ['smart:continue', 'smart:unfinished', 'smart:almost',
                               'smart:never', 'genre:RPG', 'genre:Action'])

    def test_hidden_shelf_makes_room(self):
        games = [game(f'p{i}', 60, i) for i in range(3)] + [game(f'n{i}') for i in range(3)]
        got = smart.shelves(games, {}, hidden={'smart:continue'}, now=NOW)
        self.assertEqual(keys(got), ['smart:never'])

    def test_top_genres(self):
        games = [game(s) for s in 'abcdef']
        facts = {'a': fact(genres=('RPG',)), 'b': fact(genres=('RPG', 'Horror')),
                 'c': fact(genres=('Horror',)), 'd': fact(genres=('Indie',)),
                 'e': fact(genres=('Action',)), 'f': fact(genres=('RPG',))}
        self.assertEqual(smart.top_genres(games, facts),
                         [('RPG', 3), ('Horror', 2), ('Action', 1)])

    def test_no_repack_wording(self):
        for key, title, tip, _f in smart.RULES:
            for text in (title, tip):
                self.assertNotIn('repack', text.lower(), key)

    def test_filter_keys_list_hidden_and_small_matches(self):
        games = [game('a', 60, 1), game('b')]
        facts = {'a': fact(genres=('RPG',))}
        self.assertEqual(smart.filter_keys(games, facts, now=NOW),
                         ['smart:continue', 'smart:never', 'genre:RPG'])

    def test_labels(self):
        self.assertEqual(smart.label('smart:coop'), "Co-op")
        self.assertEqual(smart.label('genre:Racing'), "Racing")
        self.assertTrue(smart.needs_facts('genre:Racing'))
        self.assertFalse(smart.needs_facts('smart:never'))
        self.assertIn('unfinished', smart.WIDGET_RULES)


def shelf(*rules, match='all', **kw):
    return {'id': 'abc123', 'name': 'Mine', 'match': match,
            'rules': [{'field': f, 'op': o, 'value': v} for f, o, v in rules], **kw}


class UserShelves(unittest.TestCase):
    """Shelves you build from rules (w-51)."""

    def on(self, s, games, facts=None):
        return slugs(smart.user_games(s, games, facts or {}, NOW))

    def test_play_time(self):
        games = [game('none'), game('short', 30, 2), game('long', 600, 2)]
        self.assertEqual(self.on(shelf(('playtime', 'none', None)), games), ['none'])
        self.assertEqual(sorted(self.on(shelf(('playtime', 'some', None)), games)),
                         ['long', 'short'])
        self.assertEqual(self.on(shelf(('playtime', 'atleast', 5)), games), ['long'])
        self.assertEqual(sorted(self.on(shelf(('playtime', 'under', 5)), games)),
                         ['none', 'short'])

    def test_last_played_and_added(self):
        games = [game('a', 60, 3, added_at=(NOW - timedelta(days=100)).isoformat()),
                 game('b', 60, 40, added_at=(NOW - timedelta(days=5)).isoformat()),
                 game('c')]
        self.assertEqual(self.on(shelf(('last', 'within', 7)), games), ['a'])
        self.assertEqual(self.on(shelf(('last', 'over', 30)), games), ['b'])   # never: no
        self.assertEqual(self.on(shelf(('added', 'within', 30)), games), ['b'])
        self.assertEqual(self.on(shelf(('added', 'over', 90)), games), ['a'])

    def test_store_size_favourite(self):
        games = [game('a', source='steam', disk_bytes=60e9, favorite=True),
                 game('b', source='nexus', disk_bytes=2e9), game('c', source='heroic')]
        self.assertEqual(self.on(shelf(('store', 'is', 'steam')), games), ['a'])
        self.assertEqual(sorted(self.on(shelf(('store', 'not', 'steam')), games)), ['b', 'c'])
        self.assertEqual(self.on(shelf(('size', 'over', 50)), games), ['a'])
        self.assertEqual(self.on(shelf(('size', 'under', 5)), games), ['b'])   # c: unknown
        self.assertEqual(self.on(shelf(('favorite', 'yes', None)), games), ['a'])
        self.assertEqual(sorted(self.on(shelf(('favorite', 'no', None)), games)), ['b', 'c'])

    def test_fact_rules_never_match_unknown_games(self):
        games = [game('rpg'), game('act'), game('nofacts')]
        facts = {'rpg': fact(main=8, genres=('RPG',), modes=('single', 'coop')),
                 'act': fact(main=30, genres=('Action',))}
        self.assertEqual(self.on(shelf(('genre', 'is', 'RPG')), games, facts), ['rpg'])
        self.assertEqual(self.on(shelf(('genre', 'not', 'RPG')), games, facts), ['act'])
        self.assertEqual(self.on(shelf(('mode', 'has', 'coop')), games, facts), ['rpg'])
        self.assertEqual(self.on(shelf(('mode', 'lacks', 'coop')), games, facts), ['act'])
        self.assertEqual(self.on(shelf(('length', 'under', 10)), games, facts), ['rpg'])
        self.assertEqual(self.on(shelf(('length', 'over', 20)), games, facts), ['act'])

    def test_all_and_any(self):
        games = [game('a', 600, 1, source='steam'), game('b', source='steam'),
                 game('c', 600, 1, source='nexus')]
        rules = (('store', 'is', 'steam'), ('playtime', 'atleast', 5))
        self.assertEqual(self.on(shelf(*rules), games), ['a'])
        self.assertEqual(sorted(self.on(shelf(*rules, match='any'), games)), ['a', 'b', 'c'])

    def test_rules_without_a_value_are_skipped_and_no_rule_is_empty(self):
        games = [game('a', source='steam'), game('b', source='nexus')]
        self.assertEqual(self.on(shelf(('store', 'is', 'steam'), ('genre', 'is', None)), games),
                         ['a'])
        self.assertEqual(self.on(shelf(('genre', 'is', None)), games), [])
        self.assertEqual(self.on(shelf(), games), [])

    def test_ordered_by_last_played(self):
        games = [game('old', 60, 20), game('new', 60, 1), game('never')]
        self.assertEqual(self.on(shelf(('store', 'is', 'nexus')), games), ['new', 'old', 'never'])

    def test_clean_shelves(self):
        raw = [{'id': 'a1', 'name': '  Quick   RPGs ', 'match': 'any',
                'rules': [{'field': 'genre', 'op': 'is', 'value': 'RPG'},
                          {'field': 'bogus', 'op': 'is'},
                          {'field': 'playtime', 'op': 'atleast', 'value': 'lots'},
                          {'field': 'favorite', 'op': 'yes', 'value': 3}]},
               {'id': 'a1', 'name': 'dupe'}, {'name': 'no id'}, 'junk',
               {'id': '../evil'}, {'id': 'b2', 'removed': True, 'rules': 'x', 'match': 'odd'}]
        got = smart.clean_shelves(raw)
        self.assertEqual([s['id'] for s in got], ['a1', 'b2'])
        a = got[0]
        self.assertEqual(a['name'], 'Quick RPGs')
        self.assertEqual(a['match'], 'any')
        self.assertEqual(a['rules'], [{'field': 'genre', 'op': 'is', 'value': 'RPG'},
                                      {'field': 'playtime', 'op': 'atleast', 'value': None},
                                      {'field': 'favorite', 'op': 'yes', 'value': None}])
        self.assertFalse(a['removed'])
        self.assertEqual(got[1], {'id': 'b2', 'name': '', 'match': 'all', 'rules': [],
                                  'removed': True})
        self.assertEqual(smart.clean_shelves(None), [])
        many = [{'id': f'x{i}'} for i in range(smart.MAX_USER_SHELVES + 5)]
        self.assertEqual(len(smart.clean_shelves(many)), smart.MAX_USER_SHELVES)
        rules = [{'field': 'favorite', 'op': 'yes'}] * (smart.MAX_RULES + 3)
        self.assertEqual(len(smart.clean_shelf({'id': 'r', 'rules': rules})['rules']),
                         smart.MAX_RULES)

    def test_fields_offered_follow_the_facts_you_have(self):
        games = [game('a')]
        self.assertEqual(smart.fields_offered(games, {}),
                         ['playtime', 'last', 'store', 'favorite'])
        games = [game('a', added_at='2026-10-01', disk_bytes=1e9)]
        facts = {'a': fact(main=5, genres=('RPG',))}
        self.assertEqual(smart.fields_offered(games, facts),
                         ['playtime', 'last', 'added', 'store', 'size', 'favorite', 'genre',
                          'mode', 'length'])
        facts = {'a': {'genres': [], 'modes': None, 'length': None}}
        self.assertNotIn('genre', smart.fields_offered(games, facts))
        self.assertNotIn('mode', smart.fields_offered(games, facts))

    def test_values_offered(self):
        games = [game('a', source='steam'), game('b', source='nexus')]
        facts = {'a': fact(genres=('RPG', 'Horror'), modes=('single', 'coop'))}
        self.assertEqual(smart.values_for('store', games, facts),
                         [('nexus', "Repacks"), ('steam', "Steam")])
        self.assertEqual(smart.values_for('genre', games, facts),
                         [('RPG', 'RPG'), ('Horror', 'Horror')])
        self.assertEqual([v for v, _t in smart.values_for('mode', games, facts)],
                         ['single', 'coop'])
        self.assertEqual(smart.values_for('hours', games, facts)[0], (1, "1 h"))
        # a saved value nobody has any more is still offered, so it shows
        self.assertIn(('epic', "Epic"), smart.values_for('store', games, facts, 'epic'))
        self.assertIn(('Racing', 'Racing'), smart.values_for('genre', games, facts, 'Racing'))

    def test_describe_and_keys(self):
        s = shelf(('genre', 'is', 'RPG'), ('length', 'under', 10), ('playtime', 'none', None))
        self.assertEqual(smart.describe(s),
                         "Genre is RPG and Main story under 10 h and Play time none yet")
        s['match'] = 'any'
        self.assertIn(" or ", smart.describe(s))
        self.assertEqual(smart.describe(shelf()), "No rules yet")
        self.assertEqual(smart.title_of({'name': ''}), smart.UNTITLED)
        self.assertTrue(smart.is_user('user:abc123'))
        self.assertFalse(smart.is_user('user:'))
        self.assertFalse(smart.is_user('smart:never'))
        self.assertIs(smart.find_user([s], 'user:abc123'), s)
        self.assertIsNone(smart.find_user([s], 'smart:never'))

    def test_new_shelf_and_default_rules(self):
        s = smart.new_shelf('z9', ['genre', 'playtime'])
        self.assertEqual(s['rules'], [{'field': 'genre', 'op': 'is', 'value': None}])
        self.assertEqual(smart.default_rule('playtime'),
                         {'field': 'playtime', 'op': 'none', 'value': None})
        self.assertEqual(smart.default_rule('size')['value'], 25)
        self.assertEqual(smart.clean_shelf(s), s)

    def test_no_repack_wording_in_field_names(self):
        for field, (title, ops, _f) in smart.FIELDS.items():
            for text in (title, *(o[1] for o in ops)):
                self.assertNotIn('repack', text.lower(), field)

    def test_bad_values_dont_raise(self):
        games = [{'slug': 'x', 'last_played': 'garbage', 'added_at': 7, 'disk_bytes': 'big',
                  'playtime_minutes': None}]
        facts = {'x': {'length': {'main': 'n/a'}, 'modes': None, 'genres': None}}
        for field, (_t, ops, _f) in smart.FIELDS.items():
            for op, _l, kind in ops:
                value = (smart.values_for(kind, games, facts) or [(None, '')])[0][0] \
                    if kind else None
                if kind == 'many':
                    value = [smart.BANDS[field][0][0]] if field in smart.BANDS else ['2010', 'RPG']
                smart.user_games(shelf((field, op, value or 'RPG')), games, facts, NOW)

    # ---- the filter's rules (w-266) ----
    def test_released_and_score(self):
        games = [game(s) for s in 'abcd']
        facts = {'a': {'year': 2016, 'metacritic': 80}, 'b': {'year': 2015, 'igdbRating': 79.9},
                 'c': {'year': 1999}, 'd': {}}
        for rule, want in ((('released', 'after', 2015), 'a'), (('released', 'before', 2015), 'c'),
                           (('released', 'in', ['2010']), 'ab'), (('score', 'atleast', 80), 'a')):
            self.assertEqual(slugs(smart.user_games(shelf(rule), games, facts, NOW)),
                             list(want), rule)
        self.assertEqual([f for f in smart.fields_offered(games, facts)
                          if f in ('released', 'score')], ['released', 'score'])

    def test_any_of(self):
        rule = smart.clean_rule({'field': 'genre', 'op': 'in', 'value': ['RPG', 'x', 'RPG', 'Indie']})
        self.assertEqual(rule['value'], ['RPG', 'Indie'])
        self.assertEqual(smart.describe_rule(rule), "Genre is any of RPG or Indie")
        for bad in (None, 'RPG', [], ['x'], [3]):
            r = smart.clean_rule({'field': 'genre', 'op': 'in', 'value': bad})
            self.assertFalse(smart.rule_ready(r), bad)
        self.assertEqual(smart.describe_rule({'field': 'released', 'op': 'in',
                                              'value': ['2010', 'old']}),
                         "Released in the 2010s or Before 1980")

    def test_the_builder_never_offers_a_filter_group(self):
        games = [game('a', favorite=True, collections=['C'])]
        offered = smart.fields_offered(games, {'a': fact(5, ['RPG'])}, linux=True)
        self.assertFalse({'played', 'progress', 'yours'} & set(offered))

    def test_an_older_shelf_file_still_loads(self):
        old = {'id': 'a1', 'name': "Quick RPGs", 'match': 'all', 'removed': False,
               'rules': [{'field': 'genre', 'op': 'is', 'value': 'RPG'},
                         {'field': 'length', 'op': 'under', 'value': 5}]}
        self.assertEqual(smart.clean_shelves([old]), [old])

    # ---- "Start from" templates and the ProtonDB rule (w-67) ----
    def test_templates_offered_by_fields(self):
        base = ['playtime', 'last', 'store', 'favorite']
        self.assertEqual([k for k, _t in smart.templates(base)],
                         ['unfinished', 'never', 'favourites', 'blank'])
        self.assertEqual([k for k, _t in smart.templates(base + ['length', 'protondb'])],
                         ['quick', 'unfinished', 'never', 'favourites', 'linux', 'blank'])
        self.assertEqual(smart.templates([])[-1], ('blank', "Blank"))
        blank = smart.from_template('blank', ['genre'])
        self.assertEqual(blank, {'name': '', 'match': 'all',
                                 'rules': [smart.default_rule('genre')]})
        self.assertEqual(smart.from_template('nope'), smart.from_template('blank'))

    def test_template_rules_are_clean(self):
        for key, title, match, _rules in smart.TEMPLATES:
            t = smart.from_template(key)
            self.assertEqual(t['name'], title)
            s = smart.clean_shelf({'id': 'x1', **t})
            self.assertEqual(s['rules'], t['rules'], key)        # nothing dropped or blanked
            self.assertTrue(all(smart.rule_ready(r) for r in s['rules']), key)
            for r in s['rules']:
                kind = smart.value_kind(r['field'], r['op'])
                if kind in ('hours', 'days', 'length'):
                    self.assertIn(r['value'], [v for v, _l in smart.values_for(kind, [], {})])
        games = [game('short', 0), game('idle', 120, days_ago=60), game('fresh', 120, days_ago=2),
                 game('fav', 30, days_ago=1, favorite=True)]
        facts = {'short': fact(main=3)}
        got = {k: slugs(smart.user_games({'id': 'x', **smart.from_template(k)}, games, facts,
                                         NOW)) for k, *_ in smart.TEMPLATES}
        self.assertEqual(got['quick'], ['short'])
        self.assertEqual(got['unfinished'], ['idle'])
        self.assertEqual(got['never'], ['short'])
        self.assertEqual(got['favourites'], ['fav'])

    def test_protondb_rule_and_linux_only_offer(self):
        games = [game('a', protondb='platinum'), game('b', protondb='Gold'), game('c')]
        self.assertNotIn('protondb', smart.fields_offered(games, {}))
        self.assertIn('protondb', smart.fields_offered(games, {}, linux=True))
        self.assertNotIn('protondb', smart.fields_offered([game('c')], {}, linux=True))
        self.assertEqual(smart.values_for('tier', games, {}),
                         [('platinum', "Platinum"), ('gold', "Gold")])
        self.assertEqual(slugs(smart.user_games(shelf(('protondb', 'is', 'gold')), games, {},
                                                NOW)), ['b'])
        # "is not" never claims a game without a rating
        self.assertEqual(slugs(smart.user_games(shelf(('protondb', 'not', 'gold')), games, {},
                                                NOW)), ['a'])
        self.assertEqual(smart.describe_rule({'field': 'protondb', 'op': 'is',
                                              'value': 'platinum'}),
                         "ProtonDB rating is Platinum")
        self.assertEqual(smart.clean_rule({'field': 'protondb', 'op': 'is', 'value': 7}),
                         {'field': 'protondb', 'op': 'is', 'value': None})


A, B, C = '76561190000000101', '76561190000000102', '76561190000000103'


class FriendsRule(unittest.TestCase):
    """Play together (w-83): the `friends:<ids>[:multi]` filter key and the
    "Friends own (all of)" rule. `g['friends']` holds the public owners."""

    def setUp(self):
        self.games = [game('both', friends=[A, B]), game('ana', friends=[A]),
                      game('coop', friends=[A, B]), game('solo', friends=[A, B]),
                      game('unknown', friends=[A, B]), game('none')]
        self.facts = {'coop': fact(modes=('single', 'coop')), 'solo': fact(modes=('single',)),
                      'both': fact(modes=('online',)), 'unknown': {'modes': None}}
        self.public = {A, B, C}

    def on(self, rules, friends, match='all'):
        return slugs(smart.user_games(shelf(*rules, match=match), self.games, self.facts, NOW,
                                      friends=friends))

    def key(self, key, friends=None):
        return slugs(smart.games_for(key, self.games, self.facts, NOW,
                                     friends=self.public if friends is None else friends))

    def test_all_of_needs_every_friend(self):
        self.assertEqual(sorted(self.key(f'friends:{A}')),
                         ['ana', 'both', 'coop', 'solo', 'unknown'])
        self.assertEqual(sorted(self.key(f'friends:{A},{B}')),
                         ['both', 'coop', 'solo', 'unknown'])
        self.assertEqual(sorted(self.on([('friends', 'all', [A, B])], self.public)),
                         ['both', 'coop', 'solo', 'unknown'])

    def test_multi_keeps_unknown_modes_drops_single_only(self):
        self.assertEqual(sorted(self.key(f'friends:{A},{B}:multi')), ['both', 'coop', 'unknown'])
        self.assertEqual(sorted(self.on([('friends', 'all_multi', [A, B])], self.public)),
                         ['both', 'coop', 'unknown'])
        self.assertTrue(smart.multiplayer(None))
        self.assertTrue(smart.multiplayer({'modes': []}))
        self.assertTrue(smart.multiplayer({'modes': ['single', 'local']}))
        self.assertFalse(smart.multiplayer({'modes': ['single']}))

    def test_stale_ids_dropped_remaining_still_match(self):
        gone = '76561190000000999'
        self.assertEqual(sorted(self.key(f'friends:{A},{gone}')),
                         ['ana', 'both', 'coop', 'solo', 'unknown'])
        self.assertEqual(sorted(self.on([('friends', 'all', [A, gone])], self.public)),
                         ['ana', 'both', 'coop', 'solo', 'unknown'])
        # No friend left: the key shows nothing, the rule is skipped
        self.assertEqual(self.key(f'friends:{gone}'), [])
        self.assertEqual(self.on([('friends', 'all', [gone])], self.public), [])
        self.assertEqual(sorted(self.on([('friends', 'all', [gone]), ('playtime', 'none', None)],
                                        self.public)), sorted(slugs(self.games)))
        # A private friend counts as gone (only public ids are passed)
        self.assertEqual(sorted(self.key(f'friends:{A},{B}', friends={A})),
                         ['ana', 'both', 'coop', 'solo', 'unknown'])

    def test_no_friends_data_matches_nothing(self):
        self.assertEqual(slugs(smart.games_for(f'friends:{A}', self.games, self.facts, NOW)), [])
        self.assertEqual(self.on([('friends', 'all', [A])], None), [])
        self.assertEqual(sorted(self.on([('friends', 'all', [A]), ('playtime', 'none', None)],
                                        None, match='any')), sorted(slugs(self.games)))
        # A plain rule needs no friends at all
        self.assertEqual(len(self.on([('playtime', 'none', None)], None)), len(self.games))

    def test_clean_rule_keeps_ids_drops_junk(self):
        clean = smart.clean_rule({'field': 'friends', 'op': 'all_multi',
                                  'value': [A, 'x', 7, A, '', B, None]})
        self.assertEqual(clean, {'field': 'friends', 'op': 'all_multi', 'value': [A, B]})
        self.assertEqual(smart.clean_rule({'field': 'friends', 'op': 'all', 'value': A}),
                         {'field': 'friends', 'op': 'all', 'value': None})
        self.assertEqual(smart.clean_rule({'field': 'friends', 'op': 'all', 'value': ['x']}),
                         {'field': 'friends', 'op': 'all', 'value': None})
        self.assertIsNone(smart.clean_rule({'field': 'friends', 'op': 'any', 'value': [A]}))
        s = smart.clean_shelf(shelf(('friends', 'all', [A, B])))
        self.assertEqual(s['rules'], [{'field': 'friends', 'op': 'all', 'value': [A, B]}])

    def test_empty_ids_not_ready(self):
        self.assertFalse(smart.rule_ready({'field': 'friends', 'op': 'all', 'value': []}))
        self.assertFalse(smart.rule_ready({'field': 'friends', 'op': 'all', 'value': None}))
        self.assertTrue(smart.rule_ready({'field': 'friends', 'op': 'all', 'value': [A]}))

    def test_key_round_trip_and_bad_keys(self):
        k = smart.friends_key([B, A, B], multi=True)
        self.assertEqual(k, f'friends:{B},{A}:multi')
        self.assertTrue(k.startswith(smart.KEY_PREFIXES))
        self.assertEqual(smart.parse_friends_key(k), ([B, A], True))
        self.assertEqual(smart.parse_friends_key(smart.friends_key([A], multi=False)),
                         ([A], False))
        self.assertEqual(smart.friends_key([], multi=True), '')
        for bad in ('friends:', 'friends::multi', 'friends:abc', f'friends:{A}:solo',
                    f'friends:{A},,{B}', 'smart:coop', None, 7, f'friends:{A}' + ',1' * 200):
            self.assertIsNone(smart.parse_friends_key(bad), bad)
        # Never offered by the automatic filter keys
        games = [game('a', friends=[A]), game('b', friends=[A]), game('c', friends=[A])]
        self.assertFalse(any(k.startswith('friends:')
                             for k in smart.filter_keys(games, {}, NOW)))

    def test_describe_names_and_not_offered(self):
        names = {A: "Ana", B: "Ben"}
        s = shelf(('friends', 'all_multi', [A, B]))
        self.assertEqual(smart.describe(s, names=names),
                         "Friends own (all of) Ana and Ben, more than one player")
        self.assertEqual(smart.describe_rule({'field': 'friends', 'op': 'all', 'value': [A, C]},
                                             names=names),
                         "Friends own (all of) Ana +1")
        self.assertEqual(smart.describe_rule({'field': 'friends', 'op': 'all', 'value': [C]}),
                         "Friends own (all of) 1 friend")
        self.assertNotIn('friends', smart.fields_offered(self.games, self.facts, linux=True))
        self.assertEqual(smart.values_for('people', self.games, self.facts, [A]), [])


class Memoized(unittest.TestCase):
    """smart.memoized (w-126): a theme change asks for the same shelves again."""

    def setUp(self):
        self.games = [game('a', 10, 1, favorite=True), game('b', 0, None), game('c', 300, 90)]
        self.facts = {'a': fact(5, ('RPG',)), 'b': fact(2, ('RPG',)), 'c': fact(30)}

    def test_same_question_is_answered_once_and_equal(self):
        plain = slugs(smart.games_for('genre:RPG', self.games, self.facts, NOW))
        calls = []
        real = smart._games_for
        smart._games_for = lambda *a: calls.append(1) or real(*a)
        try:
            with smart.memoized():
                first = smart.games_for('genre:RPG', self.games, self.facts, NOW)
                again = smart.games_for('genre:RPG', list(self.games), self.facts, NOW)
                first.clear()                       # a caller may reorder its copy
                third = smart.games_for('genre:RPG', self.games, self.facts, NOW)
        finally:
            smart._games_for = real
        self.assertEqual(len(calls), 1)
        self.assertEqual(slugs(again), plain)
        self.assertEqual(slugs(third), plain)

    def test_nothing_is_kept_outside_the_block(self):
        with smart.memoized():
            smart.games_for('genre:RPG', self.games, self.facts, NOW)
        self.games.append(game('d', 5, 1))
        self.facts['d'] = fact(1, ('RPG',))
        self.assertIn('d', slugs(smart.games_for('genre:RPG', self.games, self.facts, NOW)))


if __name__ == '__main__':
    unittest.main()
