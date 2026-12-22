"""Deals without Game-db (nexus/localdeals.py, w-256): the Steam wishlist and
Steam's store prices in Game-db's shape, an optional IsThereAnyDeal key for
the lowest price ever. No network: the one fetch function is faked; ids and
keys are made up."""

import contextlib
import io
import json
import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
import tests.sandbox  # noqa: E402,F401  (HOME -> a temp dir; before any nexus import)
from nexus import gamedb, net  # noqa: E402
from nexus import localdeals as LD  # noqa: E402
from nexus.cli import friends as F  # noqa: E402
from nexus.cli import info  # noqa: E402
from nexus.gui import deals as gui_deals  # noqa: E402,F401

ME = '76561190000000001'
ITAD_KEY = 'itadkey-0123456789abcdef'                 # not a real key
T0 = 1_800_000_000.0
RELEASE = 1_800_000_000 + 30 * 86400

WISHLIST = {'response': {'items': [
    {'appid': 10, 'priority': 1, 'date_added': 1700000000},
    {'appid': 20, 'priority': 2, 'date_added': 1700000100},
    {'appid': 30, 'priority': 3, 'date_added': 1700000200},
    {'appid': 40, 'priority': 4, 'date_added': 1700000300}]}}

APPS = {
    10: {'name': 'Moss Lantern', 'release_date': {'coming_soon': False, 'date': '17 Sep, 2020'}},
    20: {'name': 'Tin Harbour', 'release_date': {'coming_soon': False, 'date': 'Mar 3, 2022'}},
    30: {'name': 'Paper Comet', 'release_date': {'coming_soon': True, 'date': 'Oct 2027'}},
    40: {'name': 'Cinder', 'release_date': {'coming_soon': True, 'date': '24 Dec, 2026'}}}

PRICES = {
    10: {'currency': 'USD', 'initial': 3999, 'final': 1999, 'discount_percent': 50,
         'initial_formatted': '$39.99', 'final_formatted': '$19.99'},
    20: {'currency': 'USD', 'initial': 1500, 'final': 1500, 'discount_percent': 0,
         'initial_formatted': '', 'final_formatted': '$15.00'}}


class _Case(unittest.TestCase):
    def setUp(self):
        for f in (LD.path(),):
            try:
                f.unlink()
            except FileNotFoundError:
                pass
        self.calls = []
        self.itad_calls = []
        self.wishlist = WISHLIST
        self.fail = None
        self.itad = {}              # appid -> lowest price, or absent
        self.key = None
        self.me = ME

        def fake_json(url, body=None, key=None):
            self.calls.append(url)
            if self.fail:
                raise self.fail
            if url.startswith(LD.ITAD):
                self.itad_calls.append((url, body, key))
                self.assertNotIn(ITAD_KEY, url)
                if '/lookup/' in url:
                    return {a: f"gid-{a[4:]}" for a in body}
                return [{'id': g, 'low': {'price': {'amount': self.itad[int(g[4:])],
                                                    'currency': 'USD'}}}
                        for g in body if int(g[4:]) in self.itad]
            if 'GetWishlist' in url:
                self.assertIn(self.me, url)
                return self.wishlist
            if 'filters=price_overview' in url:
                ids = url.split('appids=')[1].split('&')[0].split(',')
                return {a: ({'success': True, 'data': {'price_overview': PRICES[int(a)]}}
                            if int(a) in PRICES else {'success': True, 'data': []})
                        for a in ids}
            a = int(url.split('appids=')[1].split('&')[0])
            return {str(a): {'success': True, 'data': APPS[a]}}
        for p in (mock.patch.object(LD, '_json', fake_json),
                  mock.patch.object(LD, 'steamid', lambda: self.me),
                  mock.patch.object(LD, 'country', lambda: 'US'),
                  mock.patch.object(LD, 'itad_key', lambda: self.key)):
            p.start()
            self.addCleanup(p.stop)


class Wishlist(_Case):
    def test_sale_prices_come_in_game_dbs_shape(self):
        res = LD.refresh(now=T0)
        d = res['data']
        self.assertEqual((res['source'], res['error'], d['region'], d['currency']),
                         ('steam', None, 'US', 'USD'))
        by = {g['appid']: g for g in d['wishlist']}
        p = by[10]['price']
        self.assertEqual((p['current'], p['currentStr'], p['onSale'], p['cutPct'],
                          p['atHistoricalLow']), (19.99, '$19.99', True, 50, False))
        self.assertFalse(by[20]['price']['onSale'])
        self.assertIsNone(by[30]['price'])                       # unreleased, no price yet
        self.assertEqual(by[10]['title'], 'Moss Lantern')
        self.assertTrue(by[10]['steamUrl'].startswith('https://store.steampowered.com/app/10'))
        self.assertTrue(by[10]['headerImage'].startswith('https://'))
        self.assertEqual(d['radar'], {'onSaleCount': 1, 'totalNow': 19.99, 'totalSavings': 20.0})

    def test_unreleased_games_carry_their_dates_for_upcoming(self):
        d = LD.refresh(now=T0)['data']
        by = {g['appid']: g for g in d['wishlist']}
        self.assertTrue(by[40]['comingSoon'])
        self.assertEqual((by[40]['releaseDate'], by[40]['releaseDateText']),
                         ('2026-12-24T00:00:00Z', '24 Dec, 2026'))
        self.assertEqual((by[30]['releaseDate'], by[30]['releaseDateText']),
                         ('2027-10-01T00:00:00Z', 'Oct 2027'))
        self.assertFalse(gamedb.has_day(by[30]))                 # a month is vague
        self.assertTrue(gamedb.has_day(by[40]))
        soon = gamedb.upcoming(d)
        self.assertEqual([g['appid'] for g in soon], [40, 30])    # the concrete date first
        self.assertFalse(by[10]['comingSoon'])

    def test_one_request_for_prices_and_one_per_new_game(self):
        LD.refresh(now=T0)
        self.assertEqual(sum('GetWishlist' in u for u in self.calls), 1)
        self.assertEqual(sum('filters=price_overview' in u for u in self.calls), 1)
        self.assertEqual(sum('appdetails' in u and 'filters' not in u for u in self.calls), 4)

    def test_cache_is_private_and_answers_within_the_hour(self):
        LD.refresh(now=T0)
        if os.name == 'posix':
            self.assertEqual(os.stat(LD.path()).st_mode & 0o777, 0o600)
        n = len(self.calls)
        got = LD.summary(now=T0 + LD.TTL - 1)
        self.assertEqual(len(self.calls), n)
        self.assertEqual(len(got['data']['wishlist']), 4)
        self.assertFalse(got['stale'])
        LD.summary(now=T0 + LD.TTL + 1)                           # an hour on: prices again
        self.assertEqual(sum('filters=price_overview' in u for u in self.calls), 2)
        # ... but a released game's details are kept for a week, an unreleased one's a day
        self.assertEqual(sum('appdetails' in u and 'filters' not in u for u in self.calls), 4)
        LD.summary(refresh_=True, now=T0 + LD.SOON_TTL + 5)
        self.assertEqual(sum('appdetails' in u and 'filters' not in u for u in self.calls), 6)

    def test_cache_only_never_asks(self):
        got = LD.summary(cache_only=True, now=T0)
        self.assertEqual((self.calls, got['data']), ([], {}))

    def test_a_private_or_empty_wishlist_says_private_not_no_deals(self):
        self.wishlist = {'response': {}}
        res = LD.refresh(now=T0)
        self.assertEqual(res['error']['kind'], 'private')
        self.assertIn('private', res['error']['message'])
        self.assertEqual(res['data']['wishlist'], [])

    def test_a_failure_keeps_the_last_list_and_waits_before_asking_again(self):
        LD.refresh(now=T0)
        self.fail = net.NetError("offline")
        res = LD.summary(refresh_=True, now=T0 + LD.TTL + 1)
        self.assertEqual(res['error']['kind'], 'net')
        self.assertEqual(len(res['data']['wishlist']), 4)
        self.assertTrue(res['stale'])
        n = len(self.calls)
        LD.summary(now=T0 + LD.TTL + 2)                           # not every agent tick
        self.assertEqual(len(self.calls), n)

    def test_another_account_starts_over(self):
        LD.refresh(now=T0)
        self.me = '76561190000000002'
        self.calls.clear()
        LD.summary(now=T0 + 5)
        self.assertTrue(any('GetWishlist' in u for u in self.calls))

    def test_no_steam_account_asks_nothing(self):
        self.me = None
        res = LD.refresh(now=T0)
        self.assertEqual((self.calls, res['error']['kind']), ([], 'no-account'))

    def test_many_new_games_stop_at_the_time_budget_and_say_so(self):
        self.wishlist = {'response': {'items': [{'appid': a} for a in (10, 20, 30, 40)]}}
        ticks = iter(range(100))
        with mock.patch.object(LD, 'DETAIL_BUDGET', 2), \
                mock.patch.object(LD.time, 'monotonic', lambda: next(ticks)):
            first = LD.refresh(now=T0)
            self.assertEqual(len(first['data']['wishlist']), 2)
            self.assertEqual(first['partial'], {'loaded': 2, 'total': 4})
            second = LD.summary(now=T0 + LD.RETRY + 1)            # the rest, soon, not in an hour
        self.assertEqual(len(second['data']['wishlist']), 4)
        self.assertIsNone(second['partial'])

    def test_details_are_saved_as_they_come_in(self):
        self.wishlist = {'response': {'items': [{'appid': a} for a in (10, 20, 30, 40)]}}
        seen = []
        real = LD._save
        with mock.patch.object(LD, 'SAVE_EVERY', 2), \
                mock.patch.object(LD, '_save', lambda o: (seen.append(len(o['apps'])), real(o))):
            LD.refresh(now=T0)
        self.assertEqual(seen[:2], [2, 4])

    def test_a_game_steam_has_nothing_for_is_not_asked_again_at_once(self):
        real = LD._json

        def gone(url, body=None, key=None):
            if 'appids=30&' in url:
                return {'30': {'success': False}}
            return real(url, body, key)
        with mock.patch.object(LD, '_json', gone):
            res = LD.refresh(now=T0)
            self.assertEqual([g['appid'] for g in res['data']['wishlist']], [10, 20, 40])
            n = sum('appids=30&' in u for u in self.calls)
            LD.refresh(now=T0 + LD.TTL + 1)
        self.assertEqual(sum('appids=30&' in u for u in self.calls), n)

    def test_a_malformed_wishlist_answer_is_an_error_not_private(self):
        self.wishlist = []
        res = LD.refresh(now=T0)
        self.assertEqual(res['error']['kind'], 'net')

    def test_a_released_free_game_says_free(self):
        self.wishlist = {'response': {'items': [{'appid': 50}]}}
        APPS[50] = {'name': 'Gratis', 'is_free': True,
                    'release_date': {'coming_soon': False, 'date': '1 Jan, 2020'}}
        self.addCleanup(APPS.pop, 50)
        g = LD.refresh(now=T0)['data']['wishlist'][0]
        self.assertEqual((g['price']['currentStr'], g['price']['onSale']), ('Free', False))
        self.assertEqual(LD._like('Free', 4.5), 'Free')


class Itad(_Case):
    def test_without_a_key_itad_is_never_asked(self):
        LD.refresh(now=T0)
        self.assertEqual(self.itad_calls, [])

    def test_a_key_adds_the_lowest_price_and_flags_a_record(self):
        self.key = ITAD_KEY
        self.itad = {10: 19.99, 20: 9.0}
        d = LD.refresh(now=T0)['data']
        by = {g['appid']: g['price'] for g in d['wishlist']}
        self.assertEqual((by[10]['atHistoricalLow'], by[10]['historicalLowStr']), (True, '$19.99'))
        self.assertEqual((by[20]['atHistoricalLow'], by[20]['historicalLowStr']), (False, '$9.00'))
        self.assertIsNone(by[30])
        self.assertTrue(all(k == ITAD_KEY for _u, _b, k in self.itad_calls))
        self.assertNotIn(ITAD_KEY, LD.path().read_text())

    def test_lows_and_ids_are_kept_a_day(self):
        self.key = ITAD_KEY
        self.itad = {10: 5.0}
        LD.refresh(now=T0)
        n = len(self.itad_calls)
        LD.refresh(now=T0 + LD.TTL + 1)
        self.assertEqual(len(self.itad_calls), n)
        LD.refresh(now=T0 + LD.LOW_TTL + 1)
        kinds = [u.split('/')[3] for u, _b, _k in self.itad_calls[n:]]
        self.assertEqual(kinds, ['games'])                         # lookup ids are kept longer

    def test_a_bad_itad_answer_only_loses_the_lows(self):
        self.key = ITAD_KEY
        real = LD._json

        def odd(url, body=None, key=None):
            return None if url.startswith(LD.ITAD) else real(url, body, key)
        with mock.patch.object(LD, '_json', odd):
            res = LD.refresh(now=T0)
        self.assertIsNone(res['error'])
        self.assertEqual(len(res['data']['wishlist']), 4)

    def test_a_game_with_a_low_links_to_itad(self):
        self.key = ITAD_KEY
        self.itad = {10: 5.0}
        by = {g['appid']: g for g in LD.refresh(now=T0)['data']['wishlist']}
        self.assertEqual(by[10]['itadUrl'], LD.ITAD_SITE + '/steam/app/10/')
        self.assertNotIn('itadUrl', by[20])

    def test_an_itad_failure_keeps_steams_prices_and_hides_the_key(self):
        self.key = ITAD_KEY
        real = LD._json

        def boom(url, body=None, key=None):
            if url.startswith(LD.ITAD):
                raise net.NetError(f"ITAD said no (key={ITAD_KEY})")
            return real(url, body, key)
        with mock.patch.object(LD, '_json', boom):
            res = LD.refresh(now=T0)
        self.assertIsNone(res['error'])
        self.assertEqual(res['data']['wishlist'][0]['price']['currentStr'], '$19.99')
        self.assertNotIn(ITAD_KEY, LD.path().read_text())

    def test_a_low_in_another_currency_is_ignored(self):
        price = LD.price_of(PRICES[10], False)
        self.assertEqual(LD.with_low(price, {'amount': 1.0, 'currency': 'EUR'}), price)


class Formatting(unittest.TestCase):
    def test_a_low_is_written_like_the_price(self):
        self.assertEqual(LD._like('$19.99', 4.5), '$4.50')
        self.assertEqual(LD._like('19,99\u20ac', 4.5), '4,50\u20ac')
        self.assertEqual(LD._like('\u00a5 6,006', 4500), '\u00a5 4,500')
        self.assertEqual(LD._like('R$ 1.299,00', 999.5), 'R$ 999,50')

    def test_release_fields(self):
        self.assertEqual(LD.release_fields({'date': 'Coming soon'}),
                         {'releaseDate': None, 'releaseDateText': 'Coming soon'})
        self.assertEqual(LD.release_fields({'date': '2027'})['releaseDate'], None)
        self.assertEqual(LD.release_fields(None), {'releaseDate': None, 'releaseDateText': None})

    def test_mask_hides_keys(self):
        self.assertNotIn(ITAD_KEY, LD.mask(f"x {ITAD_KEY} key={ITAD_KEY}", ITAD_KEY))


class Cli(_Case):
    def run_cmd(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            info.cmd_gamedb('all', False, True)
        return json.loads(out.getvalue())

    def test_no_game_db_but_a_steam_account_answers_from_the_wishlist(self):
        with mock.patch.object(LD, 'available', lambda: True):
            got = self.run_cmd()
        self.assertEqual((got['configured'], got['source']), (True, 'steam'))
        self.assertEqual(len(got['summary']['wishlist']), 4)
        self.assertIn('repacks', got)
        self.assertIsNone(got['url'])

    def test_neither_keeps_todays_not_configured_answer(self):
        with mock.patch.object(LD, 'available', lambda: False):
            got = self.run_cmd()
        self.assertEqual(got['configured'], False)
        self.assertNotIn('source', got)
        self.assertEqual(self.calls, [])

    def test_game_db_configured_is_untouched(self):
        s = dict(gamedb.settings(), enabled=True, url='https://gdb.example.com', token='gdb_x')
        res = {'data': {'wishlist': [], 'upcoming': []}, 'fetched_at': 1.0, 'stale': False,
               'error': None}
        with mock.patch.object(gamedb, 'settings', lambda: s), \
                mock.patch.object(gamedb, 'summary', lambda refresh=False: res), \
                mock.patch.object(LD, 'available', lambda: True):
            got = self.run_cmd()
        self.assertEqual((got['configured'], got['url']), (True, 'https://gdb.example.com'))
        self.assertNotIn('source', got)
        self.assertEqual(self.calls, [])


if __name__ == '__main__':
    unittest.main()
