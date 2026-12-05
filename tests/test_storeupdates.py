"""nexus.storeupdates: the daily "is there a newer build" check for installed
store games. It asks the store's build list at most every 12 hours per game,
says nothing and writes nothing when the store can't be reached, and the
Library reads the result offline. Over a fake GOG; nothing real is asked."""

import tests.sandbox  # noqa: F401  (HOME -> a temp dir; before any nexus import)

import contextlib
import io
import json
import time
import unittest

from nexus import storeupdates as su
from nexus.sources import gog
from tests import test_gog_content as tg
from tests.test_gog_content import FakeGet, status

NOW = 1_800_000_000.0


def game(pid='1000002', slug='sample-bento', build='3333', **extra):
    return {'slug': slug, 'store': 'gog', 'store_id': pid, 'store_build': build,
            'store_platform': 'windows', **extra}


class Check(tg.Content):
    def setUp(self):
        super().setUp()
        self.asked = []

    def latest(self, entry):
        self.asked.append(entry['store_id'])
        return {'build': '4444', 'version': '2.54'}

    def stored(self):
        return json.loads(su.cache_path().read_text())

    def test_fresh_cache_asks_nothing(self):
        entries = [game()]
        su.check(entries, latest=self.latest, now=NOW)
        self.assertEqual(self.asked, ['1000002'])
        su.check(entries, latest=self.latest, now=NOW + 11 * 3600)
        self.assertEqual(self.asked, ['1000002'])

    def test_stale_asks_once_per_game(self):
        entries = [game(), game('1000003', 'other'), game('1000002', 'again')]
        su.check(entries, latest=self.latest, now=NOW)
        self.assertEqual(sorted(self.asked), ['1000002', '1000003'])
        self.asked.clear()
        su.check(entries, latest=self.latest, now=NOW + 13 * 3600)
        self.assertEqual(sorted(self.asked), ['1000002', '1000003'])

    def test_games_that_are_not_store_installs_are_not_asked(self):
        su.check([{'slug': 'x', 'repack_source': 'a'}, game()], latest=self.latest, now=NOW)
        self.assertEqual(self.asked, ['1000002'])

    def test_offline_is_quiet(self):
        su.check([game()], latest=self.latest, now=NOW)
        before = su.cache_path().read_text()

        def down(entry):
            raise gog.GogError("couldn't reach GOG", 'network')
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            got = su.check([game(), game('1000003', 'other')], latest=down, now=NOW + 13 * 3600)
        self.assertEqual((out.getvalue(), err.getvalue()), ('', ''))
        self.assertEqual(su.cache_path().read_text(), before)       # untouched
        self.assertEqual(got['gog:1000002']['build'], '4444')       # what was stored

    def test_the_first_error_stops_the_asking(self):
        calls = []

        def down(entry):
            calls.append(entry['store_id'])
            raise gog.GogError("down", 'network')
        su.check([game(), game('1000003', 'other')], latest=down, now=NOW)
        self.assertEqual(calls, ['1000002'])
        self.assertFalse(su.cache_path().exists())

    def test_signed_out_is_quiet(self):
        gog.token_path().unlink()
        get = FakeGet({})
        from unittest import mock
        from nexus import net
        with mock.patch.object(net, 'get', get):
            got = su.check([game()], now=NOW)              # the real adapter
        self.assertEqual((got, get.calls), ({}, []))
        self.assertFalse(su.cache_path().exists())

    def test_the_real_adapter_reads_the_build_list_only(self):
        from unittest import mock
        from nexus import net
        get = FakeGet({tg.BUILDS: tg.fx('builds_1000002.json')})
        with mock.patch.object(net, 'get', get):
            got = su.check([game()], now=NOW)
        self.assertEqual((got['gog:1000002']['build'], got['gog:1000002']['version']),
                         ('4444', '2.54'))
        self.assertEqual(len(get.calls), 1)

    def test_a_server_error_is_quiet_too(self):
        from unittest import mock
        from nexus import net
        with mock.patch.object(net, 'get', FakeGet({tg.BUILDS: status(500)})):
            self.assertEqual(su.check([game()], now=NOW), {})

    def test_no_store_games_makes_no_request(self):
        from unittest import mock
        from nexus import net
        get = FakeGet({})
        with mock.patch.object(net, 'get', get):
            self.assertEqual(su.check([{'slug': 'a'}], now=NOW), {})
        self.assertEqual(get.calls, [])
        self.assertFalse(su.cache_path().exists())


class Updates(tg.Content):
    def cache(self, build='4444', version='2.54'):
        su.check([game()], latest=lambda e: {'build': build, 'version': version}, now=NOW)

    def test_updates_compares_registry_build(self):
        self.cache()
        got = su.updates([game(build='3333'), game('1000003', 'other', '4444'),
                          {'slug': 'plain'}])
        self.assertEqual(got, {'sample-bento': {'build': '4444', 'version': '2.54'}})

    def test_nothing_cached_nothing_to_update(self):
        self.assertEqual(su.updates([game()]), {})

    def test_updating_flag_counts(self):
        got = su.updates([game(build='3333', store_updating='4444')])
        self.assertEqual(got['sample-bento']['build'], '4444')
        self.cache(build='3333', version='2.53')
        self.assertIn('sample-bento', su.updates([game(build='3333', store_updating='4444')]))

    def test_a_torn_cache_is_empty(self):
        su.cache_path().parent.mkdir(parents=True, exist_ok=True)
        su.cache_path().write_text('{"games": [')
        self.assertEqual(su.updates([game()]), {})


if __name__ == '__main__':
    unittest.main()
