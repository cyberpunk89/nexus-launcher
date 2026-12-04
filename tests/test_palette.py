"""The Ctrl+K palette's model (nexus/gui/palette_model.py, w-189): fuzzy
scores, the flat rank a game's actions use, and the grouped results the
search shows. Invented titles only; no Qt widgets, no network."""

import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
import tests.sandbox  # noqa: E402,F401  (HOME -> a temp dir; before any nexus import)
from nexus.gui import palette_model as pm  # noqa: E402

E = pm.Entry


def titles(groups):
    return [(t, [e.title for e in es]) for t, es in groups]


class Rank(unittest.TestCase):
    def test_existing_rank_unchanged(self):
        es = [E('command', "Move to another drive…", key='a', keywords="move"),
              E('game', "Nocturne", key='game:noc'), E('game', "Hades", key='game:hades'),
              E('command', "Disabled thing", key='x', enabled=False)]
        self.assertEqual(pm.rank(es, "noc")[0].key, 'game:noc')
        both = es + [E('action', "Nocturne", key='m', keywords="move")]
        self.assertEqual([e.key for e in pm.rank(both, "move noc")], ['m'])   # every word
        self.assertEqual([e.key for e in pm.rank(es, "", recent=['game:hades'])][:1],
                         ['game:hades'])
        self.assertEqual(pm.rank(es, "zzz"), [])
        self.assertEqual(pm.rank(es, "thing")[0].key, 'x')    # disabled still listed

    def test_fuzzy_score_unchanged(self):
        f = pm.fuzzy_score
        self.assertIsNone(f("xyz", "Hades"))
        self.assertGreater(f("had", "Hades"), f("had", "Hollow Adventure Drift"))
        self.assertIsNone(f("hk", "Shark"))
        self.assertIsNotNone(f("ark", "Shark"))

    def test_entry_caches_its_normalised_text(self):
        e = E('game', "Hollow Knight", keywords="hollow-knight")
        self.assertEqual(e.norm(), "hollow knight hollowknight")
        self.assertIs(e.norm(), e.norm())


class Grouping(unittest.TestCase):
    def test_sections_ordered_by_best_hit(self):
        es = [E('setting', "Proton for new games", "Playing", key='set:playing.proton'),
              E('page', "Proton builds", "page", key='page:proton'),
              E('game', "Protonaut", key='game:protonaut'),
              E('news', "Proton 11 released", key='news:1')]
        got = titles(pm.grouped(es, "protonaut"))
        self.assertEqual(got, [("Games", ["Protonaut"])])
        got = [t for t, _ in pm.grouped(es, "proton")]
        self.assertEqual(got[0], "Games")                     # the game bonus wins ties
        self.assertEqual(set(got), {"Games", "Settings", "Pages & commands", "News"})
        got = [t for t, _ in pm.grouped(es, "proton builds")]
        self.assertEqual(got[0], "Pages & commands")

    def test_ties_keep_the_fixed_order(self):
        es = [E('deal', "Ember Road", key='deal:1'), E('category', "Ember Road", key='cat:x'),
              E('setting', "Ember Road", key='set:a.b')]
        self.assertEqual([t for t, _ in pm.grouped(es, "ember")],
                         ["Settings", "Categories", "Deals"])

    def test_caps_per_section(self):
        es = ([E('game', f"Lantern {i}", key=f'game:{i}') for i in range(9)]
              + [E('setting', f"Lantern row {i}", key=f'set:{i}') for i in range(9)]
              + [E('command', f"Lantern cmd {i}", key=f'cmd:{i}') for i in range(9)]
              + [E('category', f"Lantern cat {i}", key=f'cat:{i}') for i in range(9)]
              + [E('deal', f"Lantern deal {i}", key=f'deal:{i}') for i in range(9)]
              + [E('news', f"Lantern news {i}", key=f'news:{i}') for i in range(9)])
        got = {t: len(es_) for t, es_ in pm.grouped(es, "lantern")}
        self.assertEqual(got, {"Games": 5, "Settings": 4, "Pages & commands": 4,
                               "Categories": 4, "Deals": 3, "News": 3})

    def test_best_first_inside_a_section(self):
        es = [E('game', "Hollow Adventure Drift", key='game:a'), E('game', "Hades", key='game:h')]
        self.assertEqual(titles(pm.grouped(es, "had")), [("Games", ["Hades",
                                                                    "Hollow Adventure Drift"])])

    def test_empty_query_recent_first(self):
        es = [E('game', "Hades", key='game:hades'), E('page', "Home", key='page:home'),
              E('command', "Surprise me", key='cmd:surprise'),
              E('setting', "Look and feel", key='set:look'),
              E('category', "RPG", key='cat:genre:RPG')]
        got = titles(pm.grouped(es, "", recent=['set:look', 'game:hades', 'gone:key']))
        self.assertEqual(got, [("Recent", ["Look and feel", "Hades"]),
                               ("Pages & commands", ["Home", "Surprise me"])])
        got = titles(pm.grouped(es, "  ", recent=['page:home']))
        self.assertEqual(got, [("Recent", ["Home"]), ("Pages & commands", ["Surprise me"])])
        self.assertEqual(titles(pm.grouped(es, ""))[0][0], "Pages & commands")

    def test_recent_is_capped(self):
        es = [E('page', f"Page {i}", key=f'page:{i}') for i in range(12)]
        got = dict(pm.grouped(es, "", recent=[f'page:{i}' for i in range(12)]))
        self.assertEqual(len(got["Recent"]), pm.RECENT_MAX)

    def test_news_and_deals_need_word_prefix(self):
        es = [E('news', "Proton Experimental gets a new build", key='news:1'),
              E('deal', "Hollow Knight", key='deal:2'),
              E('game', "Hollow Knight", key='game:hk')]
        self.assertEqual([t for t, _ in pm.grouped(es, "pexp")], [])       # scattered
        self.assertEqual([t for t, _ in pm.grouped(es, "ton")], [])        # mid-word
        self.assertEqual([t for t, _ in pm.grouped(es, "proton exp")], ["News"])
        self.assertEqual([t for t, _ in pm.grouped(es, "exp")], ["News"])
        got = [t for t, _ in pm.grouped(es, "hk")]
        self.assertEqual(got, ["Games"])                                    # games stay fuzzy
        self.assertEqual(set(t for t, _ in pm.grouped(es, "knight hol")), {"Games", "Deals"})

    def test_installed_before_owned(self):
        es = [E('game', "Moss Lantern", key='game:owned',
                game={'slug': 'owned', 'installed': False}),
              E('game', "Moss Lantern", key='game:inst', game={'slug': 'inst'})]
        got = pm.grouped(es, "moss")
        self.assertEqual([e.key for e in got[0][1]], ['game:inst', 'game:owned'])

    def test_boost_orders_inside_a_section(self):
        es = [E('deal', "Moss Lantern", key='deal:1'),
              E('deal', "Moss Lantern", key='deal:2', boost=1.0)]       # on sale
        self.assertEqual([e.key for e in pm.grouped(es, "moss")[0][1]], ['deal:2', 'deal:1'])

    def test_recent_picks_lead_in_a_query(self):
        es = [E('game', "Hades", key='game:h'), E('game', "Hades II", key='game:h2')]
        got = pm.grouped(es, "hades", recent=['game:h2'])
        self.assertEqual([e.key for e in got[0][1]], ['game:h2', 'game:h'])

    def test_punctuation_only_finds_nothing(self):
        es = [E('game', "Hades", key='g'), E('page', "Home", key='page:home')]
        for q in ("-", "!!", " - "):
            self.assertEqual(pm.grouped(es, q), [], q)
            self.assertEqual(pm.rank(es, q), [], q)
        self.assertEqual([t for t, _ in pm.grouped(es, "   ")], ["Pages & commands"])

    # ---- w-194: Ctrl+K's verbs, in an Actions section ----
    def test_title_starting_with_verb_ranks_as_title(self):
        from nexus.gui import palette_verbs as pv
        es = [E('game', "Move or Die", key='game:mod', game={'slug': 'mod'}),
              E('game', "Base", key='game:base', game={'slug': 'base'}),
              E('game', "Dies Irae", key='game:dies', game={'slug': 'dies'})]

        def offered(g):
            return [E('action', "x", key=k) for k in ('move', 'follow-base')]
        for q, first in (("move or die", "Move or Die"), ("base", "Base")):
            verbs = pv.rows(pv.parse(q), es, offered, lambda *a: a)
            got = pm.grouped(es, q, verbs=verbs)
            self.assertEqual((got[0][0], got[0][1][0].title), ("Games", first), q)
            self.assertIn("Actions", [t for t, _ in got], q)

    def test_actions_section_first_on_tie(self):
        es = [E('game', "Hades", key='game:h')]
        verb = E('verb', "Uninstall Hades…", game={'slug': 'h'})
        game_score = 100 + 1 + pm.KIND_BONUS['game'] + 1.0     # what grouped gives the game
        got = pm.grouped(es, "hades", verbs=[(game_score, verb)])
        self.assertEqual(titles(got), [("Actions", ["Uninstall Hades…"]), ("Games", ["Hades"])])
        got = pm.grouped([], "uninstall hades", verbs=[(1.0, verb)])
        self.assertEqual(titles(got), [("Actions", ["Uninstall Hades…"])])

    def test_no_hits(self):
        self.assertEqual(pm.grouped([E('game', "Hades", key='g')], "zzz"), [])


if __name__ == '__main__':
    unittest.main()
