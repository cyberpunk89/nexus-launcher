"""Ctrl+K's verbs (nexus/gui/palette_verbs.py, w-194): "uninstall hades",
"move ha", "proton ge 10 hades" — a verb word, then a game. What a verb
parses to, which rows it gives (only what the game's own menu offers) and
the line that says what Enter will do. Invented titles; no Qt, no network."""

import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
import tests.sandbox  # noqa: E402,F401  (HOME -> a temp dir; before any nexus import)
from nexus.gui import palette_model as pm  # noqa: E402
from nexus.gui import palette_verbs as pv  # noqa: E402

E = pm.Entry
PROTONS = ['GE-Proton9-20', 'GE-Proton10-3', 'Proton 9.0', 'Proton Experimental']


def game(slug, name, **kw):
    g = {'slug': slug, 'display_name': name, 'source': 'nexus', **kw}
    return E('game', name, game=g, key=f'game:{slug}', keywords=slug.replace('-', ' '))


GAMES = [game('hades', "Hades"), game('hollow', "Hollow Knight"),
         game('half', "Half Lantern"), game('haven', "Haven Deep"),
         game('moss', "Moss Lantern", source='steam')]


class Offered:
    """A fake offered(game): the game menu's keys as action entries.
    `windows`: no set-proton or follow-base (Linux-only features)."""

    def __init__(self, windows=False, disabled=()):
        self.windows, self.disabled, self.calls = windows, set(disabled), []

    def __call__(self, g):
        self.calls.append(g['slug'])
        if g.get('source') == 'steam':
            keys = ['launch', 'steam-uninstall']
        elif g.get('incomplete'):
            keys = ['launch', 'discard-incomplete']
        else:
            keys = ['launch', 'uninstall', 'move', 'backup-saves', 'restore-saves',
                    'set-proton', 'follow-base']
        if self.windows:
            keys = [k for k in keys if k not in ('set-proton', 'follow-base')]
        out = []
        for k in keys:
            off = g['slug'] in self.disabled and k != 'launch'
            label = k + ("  ·  not while it's running" if off else '')
            out.append(E('action', label, glyph='x', key=k, enabled=not off))
        return out


def run(*a):
    return a


class Parse(unittest.TestCase):
    def test_verb_and_target(self):
        p = pv.parse("uninstall hades")
        self.assertEqual((p.verb, p.keys, p.target, p.build),
                         ('uninstall', ('uninstall', 'steam-uninstall', 'discard-incomplete'),
                          "hades", None))
        p = pv.parse("Move  Ha")
        self.assertEqual((p.verb, p.target), ('move', "ha"))
        self.assertEqual(pv.parse("backup").target, "")       # a verb, no game yet
        for word, keys in (('restore', ('restore-saves',)), ('base', ('follow-base',)),
                           ('backup', ('backup-saves',)), ('proton', ('set-proton',))):
            self.assertEqual(pv.parse(f"{word} hades").keys, keys)

    def test_filler_words_dropped(self):
        self.assertEqual(pv.parse("backup saves hades").target, "hades")
        self.assertEqual(pv.parse("restore save hades").target, "hades")
        self.assertEqual(pv.parse("base profile hades").target, "hades")
        self.assertEqual(pv.parse("move hades to d").target, "hades")
        self.assertEqual(pv.parse("move to the moon").target, "to the moon")   # a title

    def test_proton_version_split(self):
        p = pv.parse("proton ge 10 hades", PROTONS)
        self.assertEqual((p.build, p.target), ('GE-Proton10-3', "hades"))
        p = pv.parse("proton GE-Proton10 hades", PROTONS)            # typed as it's named
        self.assertEqual((p.build, p.target), ('GE-Proton10-3', "hades"))
        p = pv.parse("proton default hades", PROTONS)
        self.assertIn((pv.DEFAULT_PROTON, "hades"), p.splits)
        p = pv.parse("proton hades", PROTONS)
        self.assertEqual((p.build, p.target), (None, "hades"))
        p = pv.parse("proton with experimental hades", PROTONS)
        self.assertEqual((p.build, p.target), ('Proton Experimental', "hades"))
        p = pv.parse("proton ge 10 hades")                   # names not loaded yet
        self.assertEqual([t for _b, t in p.splits], ["ge 10 hades", "10 hades", "hades"])
        p = pv.parse("proton witcher3", PROTONS)             # the target stays as typed
        self.assertEqual([t for _b, t in p.splits], ["witcher3"])

    def test_verbs_this_machine_lacks_do_not_parse(self):
        windows = {'uninstall', 'move', 'backup', 'restore'}
        self.assertIsNone(pv.parse("proton hades", allowed=windows))
        self.assertIsNone(pv.parse("base", allowed=windows))
        self.assertEqual(pv.parse("move hades", allowed=windows).target, "hades")

    def test_no_verb_word_no_parse(self):
        for q in ("", "   ", "hades", "uninst hades", "moved hades", "-", "play hades"):
            self.assertIsNone(pv.parse(q), q)


class Rows(unittest.TestCase):
    def test_only_offered_keys(self):
        got = pv.rows(pv.parse("proton ha"), GAMES, Offered(windows=True), run)
        self.assertEqual(got, [])                             # Windows: no set-proton
        got = pv.rows(pv.parse("base ha"), GAMES, Offered(windows=True), run)
        self.assertEqual(got, [])
        got = pv.rows(pv.parse("uninstall moss"), GAMES, Offered(windows=True), run)
        self.assertEqual([(e.kind, e.title, e.game['slug']) for _s, e in got],
                         [('verb', "Uninstall Moss Lantern in Steam…", 'moss')])
        self.assertIs(got[0][1].run()[2], pv.ASK)                # asks in the modal first
        half = [game('half', "Half Lantern", incomplete=True)]
        (_s, e), = pv.rows(pv.parse("uninstall half"), half, Offered(), run)
        self.assertEqual((e.title, e.run()[0], e.run()[2]),
                         ("Discard Half Lantern's unfinished install…", 'discard-incomplete',
                          pv.ASK))
        self.assertEqual(e.preview, "Discard Half Lantern's unfinished install: asks first")
        got = pv.rows(pv.parse("move moss"), GAMES, Offered(), run)
        self.assertEqual(got, [])                             # Steam moves its own games
        got = pv.rows(pv.parse("uninstall hades"), GAMES, Offered(), run)
        (score, e), = got
        self.assertEqual((e.title, e.key, e.enabled), ("Uninstall Hades…", '', True))
        self.assertEqual(e.run(), ('uninstall', GAMES[0].game, pv.ASK))
        self.assertGreater(score, 100)                        # "hades" starts the title

    def test_disabled_target_shows_reason(self):
        (_s, e), = pv.rows(pv.parse("backup hades"), GAMES, Offered(disabled={'hades'}), run)
        self.assertFalse(e.enabled)
        self.assertEqual(e.hint, "not while it's running")

    def test_actions_only_for_top_targets(self):
        offered = Offered()
        got = pv.rows(pv.parse("move ha"), GAMES, offered, run)
        self.assertLessEqual(len(offered.calls), 3)
        self.assertEqual(len(got), len(offered.calls))
        self.assertEqual(got[0][1].game['slug'], 'hades')    # the best match first
        self.assertEqual(pv.rows(pv.parse("move zzz"), GAMES, offered, run), [])

    def test_verb_without_a_game_is_a_note(self):
        (score, e), = pv.rows(pv.parse("uninstall"), GAMES, Offered(), run)
        self.assertEqual((e.kind, e.title, e.enabled), ('note', "Uninstall: type a game's name",
                                                         False))

    def test_proton_row_runs_the_build(self):
        (_s, e), = pv.rows(pv.parse("proton ge 10 hades", PROTONS), GAMES, Offered(), run)
        self.assertEqual(e.run(), ('set-proton', GAMES[0].game, 'GE-Proton10-3'))
        (_s, e), = pv.rows(pv.parse("proton hades", PROTONS), GAMES, Offered(), run)
        self.assertEqual(e.run(), ('set-proton', GAMES[0].game, None))
        (_s, e), = pv.rows(pv.parse("proton default hades", PROTONS), GAMES, Offered(), run)
        self.assertIs(e.run()[2], pv.DEFAULT_PROTON)
        # A build really named "default" is that build, not the sentinel.
        (_s, e), = pv.rows(pv.parse("proton default hades", ['default']), GAMES, Offered(), run)
        self.assertEqual(e.run()[2], 'default')
        self.assertIsNot(e.run()[2], pv.DEFAULT_PROTON)

    def test_proton_before_names_load_still_finds_the_game(self):
        (_s, e), = pv.rows(pv.parse("proton ge 10 hades"), GAMES, Offered(), run)
        self.assertEqual((e.title, e.preview, e.run()[2]),
                         ("Proton version for Hades…", "Choose a Proton for Hades…", None))

    def test_proton_split_prefers_the_target_that_matches(self):
        games = GAMES + [game('7dtd', "7 Days to Die"), game('dd', "Default Dash")]
        got = pv.rows(pv.parse("proton 7 days to die", PROTONS + ['Proton 7.0']), games,
                      Offered(), run)
        self.assertEqual((got[0][1].game['slug'], got[0][1].run()[2]), ('7dtd', None))
        got = pv.rows(pv.parse("proton default dash", PROTONS), games, Offered(), run)
        self.assertEqual((got[0][1].game['slug'], got[0][1].run()[2]), ('dd', None))
        got = pv.rows(pv.parse("proton default hades", PROTONS), games, Offered(), run)
        self.assertEqual((got[0][1].game['slug'], got[0][1].run()[2]),
                         ('hades', pv.DEFAULT_PROTON))
        (_s, e), = pv.rows(pv.parse("proton ge", PROTONS), games, Offered(), run)
        self.assertEqual(e.kind, 'note')                        # a build, no game yet


class Preview(unittest.TestCase):
    def test_texts(self):
        p = pv.preview
        self.assertEqual(p('set-proton', "Hades", 'GE-Proton10-3', 'Proton 9.0'),
                         "Play Hades with GE-Proton10-3 from now on (now: Proton 9.0)")
        self.assertEqual(p('set-proton', "Hades", 'GE-Proton10-3'),
                         "Play Hades with GE-Proton10-3 from now on")
        self.assertEqual(p('set-proton', "Hades"), "Choose a Proton for Hades…")
        self.assertEqual(p('set-proton', "Hades", pv.DEFAULT_PROTON),
                         "Play Hades with the default Proton from now on")
        self.assertEqual(p('steam-uninstall', "Hades"),
                         "Uninstall Hades through Steam: asks here first, then Steam asks too")
        for key in ('uninstall', 'discard-incomplete', 'move', 'backup-saves', 'restore-saves',
                    'follow-base'):
            self.assertIn("Hades", p(key, "Hades"), key)
        (_s, e), = pv.rows(pv.parse("proton ge 10 hades", PROTONS),
                           [game('hades', "Hades", proton='Proton 9.0')], Offered(), run)
        self.assertEqual(e.preview, "Play Hades with GE-Proton10-3 from now on "
                                    "(now: Proton 9.0)")


class PickProton(unittest.TestCase):
    def test_newest_matching_build(self):
        self.assertEqual(pv.pick_proton(['ge', 'hades'], PROTONS), ('GE-Proton10-3', 1))
        self.assertEqual(pv.pick_proton(['ge', '9', 'hades'], PROTONS), ('GE-Proton9-20', 2))
        self.assertEqual(pv.pick_proton(['ge', '10', '3'], PROTONS), ('GE-Proton10-3', 3))
        self.assertEqual(pv.pick_proton(['exp'], PROTONS), ('Proton Experimental', 1))
        self.assertEqual(pv.pick_proton(['hades'], PROTONS), (None, 0))
        self.assertEqual(pv.pick_proton(['ge'], []), (None, 0))
        self.assertEqual(pv.natural_key('GE-Proton10-3') > pv.natural_key('GE-Proton9-20'),
                         True)


if __name__ == '__main__':
    unittest.main()
