"""Settings > Accounts and keys (w-237): what each account's card says, from
what Nexus already knows (the CLI's last answers and config.toml). Pure: no
Qt, no network. There is never an overall "N of M linked" count; only the
accounts that need the user show up anywhere outside their card."""

import tests.sandbox  # noqa: F401  (HOME -> a temp dir; before any nexus import)

import time
import unittest
from datetime import datetime

from nexus.gui import accounts as A

NOW = datetime(2026, 12, 5, 15, 0).timestamp()
TODAY_1126 = datetime(2026, 12, 5, 11, 26).timestamp()
DEC_1 = datetime(2026, 12, 1, 21, 40).timestamp()
DEC_3 = datetime(2026, 12, 3, 9, 0).timestamp()


class StoreStatus(unittest.TestCase):
    def test_looking_until_the_cli_answers(self):
        st = A.store_status('epic', "Epic Games", None, '', NOW)
        self.assertEqual((st.state, st.chip), ('looking', "Looking…"))
        self.assertIsNone(st.action)

    def test_signed_out_is_not_linked_and_offers_sign_in(self):
        st = A.store_status('gog', "GOG", {'signed_in': False, 'count': 0}, '', NOW)
        self.assertEqual((st.state, st.chip), ('off', "Not linked"))
        self.assertEqual((st.action, st.verb, st.fix_row), ("Sign in", 'go', 'gog_open'))

    def test_linked_says_games_and_when_read(self):
        st = A.store_status('gog', "GOG", {'signed_in': True, 'count': 42,
                                           'synced_at': TODAY_1126, 'error': None}, '', NOW)
        self.assertEqual((st.state, st.chip), ('linked', "Linked"))
        self.assertEqual(st.line, "42 games · read today 11:26")
        self.assertEqual((st.action, st.verb), ("Sync now", 'sync'))
        self.assertEqual(st.facts, [("42 games", "Listed"), ("today 11:26", "Last read")])
        st = A.store_status('gog', "GOG", {'signed_in': True, 'count': 1, 'synced_at': None},
                            '', NOW)
        self.assertEqual(st.line, "1 game · not read yet")

    def test_just_signed_in_reads_rather_than_says_nothing(self):
        st = A.store_status('epic', "Epic Games", {'signed_in': True, 'reading': True}, '', NOW)
        self.assertEqual(st.state, 'looking')
        self.assertNotIn("0 games", st.line)
        self.assertIn("Reading your Epic Games games", st.line)

    def test_ran_out_sign_in_needs_you(self):
        st = A.store_status('epic', "Epic Games", {
            'signed_in': True, 'count': 18, 'synced_at': DEC_1,
            'error': {'kind': 'auth', 'message': "Sign in to Epic again", 'at': DEC_3}}, '', NOW)
        self.assertEqual((st.state, st.chip), ('needs', "Needs you"))
        self.assertEqual(st.line, "The sign-in ran out on 3 Dec. Your 18 games stay listed.")
        self.assertIsNone(st.action)                     # Details is the way in
        self.assertEqual(st.fix_row, 'epic_open')
        self.assertIn(("3 Dec", "Sign-in ran out"), st.facts)
        self.assertIn(("1 Dec 21:40", "Last read"), st.facts)

    def test_a_failed_read_is_said_but_does_not_need_you(self):
        st = A.store_status('gog', "GOG", None, "boom", NOW)
        self.assertNotEqual(st.state, 'needs')
        self.assertEqual(st.chip, "Can't tell")
        self.assertIn("boom", st.line)
        st = A.store_status('gog', "GOG", {'signed_in': True, 'count': 2, 'synced_at': DEC_1,
                                           'error': {'kind': 'network', 'message': "Offline"}},
                            '', NOW)
        self.assertEqual(st.state, 'linked')


class ServiceStatus(unittest.TestCase):
    def test_gamedb(self):
        st = A.gamedb_status(enabled=True, url=True, token=True)
        self.assertEqual(st.state, 'linked')
        st = A.gamedb_status(enabled=True, url=True, token=False)
        self.assertEqual((st.state, st.fix_row), ('needs', 'gamedb_token'))
        self.assertEqual(A.gamedb_status(enabled=True, url=False, token=True).fix_row,
                         'gamedb_url')
        st = A.gamedb_status(enabled=False, url=True, token=True)
        self.assertEqual((st.state, st.chip, st.verb, st.fix_row),
                         ('off', "Not linked", 'go', 'deals'))

    def test_sgdb_never_needs_you(self):
        st = A.sgdb_status(False)
        self.assertEqual((st.state, st.action, st.fix_row), ('off', "Add a key", 'sgdb_key'))
        self.assertIn("Steam only", st.line)
        self.assertEqual(A.sgdb_status(True).state, 'linked')

    def test_steam_friends(self):
        ans = {'counts': {'total': 10, 'public': 7, 'private': 3},
               'account': {'persona': "Player One"},
               'updated': datetime.fromtimestamp(NOW - 12 * 60).isoformat(), 'error': None}
        st = A.steam_status(ans, enabled=True, have_key=True, now=NOW)
        self.assertEqual((st.state, st.action, st.verb), ('linked', "Refresh now", 'refresh'))
        self.assertTrue(st.line.startswith("Player One · 10 friends"), st.line)
        self.assertIn("updated 12 min ago", st.line)
        st = A.steam_status(None, enabled=True, have_key=True, now=NOW)
        self.assertEqual(st.state, 'looking')
        st = A.steam_status(None, enabled=True, have_key=True, err="timed out", now=NOW)
        self.assertEqual((st.chip, st.verb), ("Can't tell", 'refresh'))     # not Looking forever
        self.assertIn("timed out", st.line)
        st = A.steam_status(None, enabled=False, have_key=False, now=NOW)
        self.assertEqual((st.state, st.fix_row), ('off', 'steam_web_api_key'))
        st = A.steam_status(None, enabled=False, have_key=True, now=NOW)
        self.assertEqual((st.state, st.fix_row), ('off', 'friends'))

    def test_steam_owned_games_from_the_key(self):
        """w-246: the key's GetOwnedGames answer ('owned' in the friends
        answer): a count when it lists games, a plain line when the
        profile's game details are private, with friends on or off."""
        ans = {'counts': {'total': 1}, 'account': {'persona': "P"}, 'error': None,
               'owned': {'status': 'games', 'count': 312}}
        st = A.steam_status(ans, enabled=True, have_key=True, now=NOW)
        self.assertIn(("312", "Games you own"), st.facts)
        self.assertNotIn(A.OWNED_PRIVATE, st.line)
        ans['owned'] = {'status': 'empty', 'count': 0}
        st = A.steam_status(ans, enabled=True, have_key=True, now=NOW)
        self.assertEqual(st.state, 'linked')
        self.assertIn(A.OWNED_PRIVATE, st.line)
        self.assertIn(("Private", "Games you own"), st.facts)
        st = A.steam_status(ans, enabled=False, have_key=True, now=NOW)
        self.assertEqual((st.state, st.fix_row), ('off', 'friends'))
        self.assertIn(A.OWNED_PRIVATE, st.line)
        self.assertIn("Game details", A.OWNED_PRIVATE)

    def test_steam_refused_key_or_private_list_needs_you(self):
        for kind, row in (('bad-key', 'steam_web_api_key'), ('private-list', 'friends_privacy'),
                          ('no-account', 'steam_account')):
            ans = {'counts': {}, 'error': {'kind': kind, 'message': "Steam said no."}}
            st = A.steam_status(ans, enabled=True, have_key=True, now=NOW)
            self.assertEqual((st.state, st.line, st.fix_row), ('needs', "Steam said no.", row))
        ans = {'counts': {'total': 2}, 'error': {'kind': 'rate', 'message': "Wait."}}
        self.assertEqual(A.steam_status(ans, enabled=True, have_key=True, now=NOW).state,
                         'linked')                       # a note, not a problem


class Summary(unittest.TestCase):
    def sts(self, **over):
        base = {'gog': A.store_status('gog', "GOG", {'signed_in': False}, '', NOW),
                'epic': A.store_status('epic', "Epic Games", {'signed_in': False}, '', NOW),
                'gamedb': A.gamedb_status(False, False, False),
                'sgdb': A.sgdb_status(False),
                'steam': A.steam_status(None, False, False, now=NOW)}
        return {**base, **over}

    def test_overview_line_never_counts_linked(self):
        sts = self.sts(gog=A.store_status('gog', "GOG", {'signed_in': True, 'count': 3}, '', NOW),
                       sgdb=A.sgdb_status(True))
        line = A.overview_line(sts)
        self.assertEqual(line, "Stores, services and keys")
        self.assertNotRegex(line, r"\d")

    def test_overview_line_names_who_needs_you(self):
        epic = A.store_status('epic', "Epic Games", {
            'signed_in': True, 'count': 1, 'error': {'kind': 'auth', 'at': DEC_3}}, '', NOW)
        self.assertEqual(A.needs(self.sts(epic=epic)), ['epic'])
        self.assertEqual(A.overview_line(self.sts(epic=epic)), "Epic Games needs you")
        gdb = A.gamedb_status(True, True, False)
        self.assertEqual(A.overview_line(self.sts(epic=epic, gamedb=gdb)),
                         "Epic Games and Game-db need you")

    def test_worth_items_only_for_needs_you(self):
        self.assertEqual(A.worth_items(self.sts()), [])           # no SGDB-key nag
        gdb = A.gamedb_status(True, True, False)
        items = A.worth_items(self.sts(gamedb=gdb))
        self.assertEqual(items, [("Deals is on without a Game-db token", gdb.line,
                                  "Add a token", 'accounts', 'gamedb_token')])

    def test_every_row_has_an_account(self):
        self.assertEqual([a.key for a in A.ACCOUNTS], ['gog', 'epic', 'gamedb', 'sgdb', 'steam'])
        self.assertEqual(A.account_of_group('friends'), 'steam')
        self.assertEqual(A.account_of_group('sgdb'), 'sgdb')
        self.assertEqual(A.ADV_OWNER['friends_steamid'], 'steam')
        self.assertEqual(A.ADV_OWNER['device'], 'gamedb')

    def test_all_statuses_in_account_order(self):
        sts = A.all_statuses([('epic', "Epic Games", None, ''), ('gog', "GOG", None, '')],
                             (False, False, False), True, (None, False, False), NOW)
        self.assertEqual(list(sts), ['gog', 'epic', 'gamedb', 'sgdb', 'steam'])
        self.assertEqual(sts['sgdb'].state, 'linked')

    def test_unset_errors_live_here(self):
        from nexus.gui import friends
        self.assertIs(friends.UNSET_ERRORS, A.UNSET_ERRORS)

    def test_ago_moved_here(self):
        now = 1_765_000_000.0                       # fixed: no clock round-trip (Windows lands under 120 s)
        iso = datetime.fromtimestamp(now - 150).isoformat()
        self.assertEqual(A._ago_text(iso, now=now), "updated 2 min ago")


if __name__ == '__main__':
    unittest.main()
