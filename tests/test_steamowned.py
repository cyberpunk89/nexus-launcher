"""Owned Steam games from the user's own Web API key (nexus/steamowned.py,
w-246): GetOwnedGames into a private cache every 24 h, read offline, merged
with Game-db's list by appid. Steam is faked at friends._get; ids and keys
are made up."""

import json
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
import tests.sandbox  # noqa: E402,F401  (HOME -> a temp dir; before any nexus import)
from nexus import steamowned as SO  # noqa: E402
from nexus.cli import friends as F  # noqa: E402

KEY = 'ABCDEF0123456789ABCDEF0123456789'          # not a real key
ME = '76561190000000001'
OTHER = '76561190000000002'

GAMES = {'response': {'game_count': 2, 'games': [
    {'appid': 10, 'name': 'Counter-Strike', 'playtime_forever': 90, 'rtime_last_played': 1700000000},
    {'appid': 20, 'name': 'Team Fortress Classic', 'playtime_forever': 0, 'rtime_last_played': 0},
    {'appid': 'x', 'name': 'broken'}]}}


class _Case(unittest.TestCase):
    def setUp(self):
        try:
            SO.path().unlink()
        except FileNotFoundError:
            pass
        self.calls = []
        self.answer = GAMES
        self.fail = None

        def fake_get(path, params, key):
            self.calls.append((path, params))
            self.assertEqual(key, KEY)
            if self.fail:
                raise self.fail
            return 200, self.answer
        self.key, self.me = KEY, ME
        for p in (mock.patch.object(F, '_get', fake_get),
                  mock.patch.object(F, 'settings', lambda: {'key': self.key, 'enabled': False,
                                                            'steamid': None}),
                  mock.patch.object(F, 'whose', lambda cfg=None: {'steamid': self.me,
                                                                  'persona': 'Me',
                                                                  'source': 'steam'}),
                  mock.patch('nexus.gamedb.owned_library', lambda: self.gamedb)):
            p.start()
            self.addCleanup(p.stop)
        self.gamedb = []


class Refresh(_Case):
    def test_reads_owned_games_with_names_into_a_private_cache(self):
        st = SO.refresh(now=1000.0)
        self.assertEqual((st['status'], st['count'], st['error']), ('games', 2, None))
        path, params = self.calls[0]
        self.assertEqual(path, 'IPlayerService/GetOwnedGames/v1')
        self.assertEqual((params['steamid'], params['include_appinfo']), (ME, 1))
        if os.name == 'posix':                       # Windows has no POSIX modes
            self.assertEqual(os.stat(SO.path()).st_mode & 0o777, 0o600)
        lib = SO.owned_library()
        self.assertEqual([(g['appid'], g['title'], g['playtimeMinutes']) for g in lib],
                         [(10, 'Counter-Strike', 90), (20, 'Team Fortress Classic', 0)])
        self.assertTrue(lib[0]['lastPlayedAt'].endswith('Z'))
        self.assertIsNone(lib[1]['lastPlayedAt'])

    def test_asks_steam_once_a_day_unless_forced(self):
        SO.refresh(now=1000.0)
        SO.refresh(now=1000.0 + SO.TTL - 1)
        self.assertEqual(len(self.calls), 1)
        SO.refresh(now=1000.0 + SO.TTL - 1, force=True)
        SO.refresh(now=1000.0 + 2 * SO.TTL)
        self.assertEqual(len(self.calls), 3)

    def test_private_game_details_say_empty(self):
        self.answer = {'response': {}}
        st = SO.refresh(now=1000.0)
        self.assertEqual((st['status'], st['count']), ('empty', 0))
        self.assertEqual(SO.status()['status'], 'empty')
        self.assertEqual(SO.owned_library(), [])

    def test_a_refused_key_keeps_the_last_good_list_and_never_shows_the_key(self):
        SO.refresh(now=1000.0)
        self.fail = F.FriendsError('bad-key', f"Steam refused key={KEY}", 401)
        st = SO.refresh(now=1000.0 + SO.TTL + 1)
        self.assertEqual(st['error']['kind'], 'bad-key')
        self.assertNotIn(KEY, json.dumps(st) + SO.path().read_text())
        self.assertEqual(len(SO.owned_library()), 2)
        # a failure waits for the next day too, not every agent tick
        SO.refresh(now=1000.0 + SO.TTL + 2)
        self.assertEqual(len(self.calls), 2)

    def test_no_key_or_no_account_asks_nothing(self):
        self.key = None
        self.assertIsNone(SO.refresh(now=1.0)['status'])
        self.key, self.me = KEY, None
        self.assertIsNone(SO.refresh(now=1.0)['status'])
        self.assertEqual(self.calls, [])

    def test_another_accounts_cache_is_dropped(self):
        SO.refresh(now=1000.0)
        self.me = OTHER
        self.assertEqual(SO.owned_library(), [])
        self.answer = {'response': {'game_count': 0, 'games': []}}
        st = SO.refresh(now=1001.0)
        self.assertEqual((st['status'], st['count']), ('games', 0))

    def test_without_a_key_the_cache_is_not_offered(self):
        SO.refresh(now=1000.0)
        self.key = None
        self.assertEqual(SO.owned_library(), [])


class Merge(_Case):
    def test_gamedb_and_the_key_give_one_row_per_game(self):
        SO.refresh(now=1000.0)
        self.gamedb = [{'appid': 10, 'title': 'CS (Game-db)', 'playtimeMinutes': 5},
                       {'appid': 30, 'title': 'Only on Game-db'}]
        lib = SO.owned_library()
        self.assertEqual([(g['appid'], g['title']) for g in lib],
                         [(10, 'CS (Game-db)'), (30, 'Only on Game-db'),
                          (20, 'Team Fortress Classic')])

    def test_the_most_play_time_wins(self):
        SO.refresh(now=1000.0)
        self.gamedb = [{'appid': 10, 'title': 'CS', 'playtimeMinutes': 5}]
        self.assertEqual(SO.owned_library()[0]['playtimeMinutes'], 90)

    def test_a_broken_cache_reads_as_nothing(self):
        SO.path().parent.mkdir(parents=True, exist_ok=True)
        SO.path().write_text('{not json')
        self.gamedb = [{'appid': 30, 'title': 'x'}]
        self.assertEqual([g['appid'] for g in SO.owned_library()], [30])
        self.assertIsNone(SO.status()['status'])


if __name__ == '__main__':
    unittest.main()
