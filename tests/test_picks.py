"""Which game to put forward (nexus/picks.py): no Qt, so it runs without PyQt6."""

import random
import subprocess
import sys
import unittest
from datetime import datetime
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
import tests.sandbox  # noqa: E402,F401  (HOME -> a temp dir; before any nexus import)
from nexus import picks  # noqa: E402

NOW = datetime(2026, 10, 14)


def game(slug, **kw):
    return {'slug': slug, 'title': slug.title(), 'status': 'installed', **kw}


class Picks(unittest.TestCase):
    def test_no_qt(self):
        out = subprocess.run([sys.executable, '-c', "import sys, nexus.picks; "
                              "print([m for m in sys.modules if 'PyQt' in m or m == 'nexus.gui'])"],
                             cwd=REPO, capture_output=True, text=True, timeout=60)
        self.assertEqual(out.stdout.strip(), '[]', out.stderr)

    def test_only_what_can_be_started(self):
        games = [game('ona'), game('hid', hidden=True), game('run', playing=True),
                 game('part', incomplete=True), game('start', launching=True)]
        self.assertEqual(picks.surprise_pick(games, random.Random(1), now=NOW)['slug'], 'ona')
        self.assertIsNone(picks.surprise_pick(games[1:], random.Random(1), now=NOW))

    def test_a_recent_pick_comes_back_only_when_alone(self):
        two = [game('ona'), game('twill')]
        got = {picks.surprise_pick(two, random.Random(i), recent=('ona',), now=NOW)['slug']
               for i in range(20)}
        self.assertEqual(got, {'twill'})
        self.assertEqual(picks.surprise_pick(two[:1], random.Random(1), recent=('ona',),
                                             now=NOW)['slug'], 'ona')

    def test_vibes_without_facts(self):
        got = picks.vibe_pools([game('ona'), game('twill', last_played='2026-10-01T10:00:00',
                                                  playtime_minutes=90)], None, NOW)
        self.assertEqual(list(got)[0], 'any')
        self.assertEqual(len(got['any']), 2)
        self.assertNotIn('coop', got)

    def test_featured_starts_with_what_runs_and_never_repeats(self):
        games = [game('new', added_at='2026-10-10'), game('last', last_played='2026-10-12'),
                 game('fav', favorite=True, last_played='2026-10-11'), game('run', playing=True)]
        got = [g['slug'] for g in picks.featured_games(games)]
        self.assertEqual(got[:3], ['run', 'last', 'fav'])
        self.assertEqual(len(got), len(set(got)))


if __name__ == '__main__':
    unittest.main()
