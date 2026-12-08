"""Tests for nexus/freebies.py: GamerPower giveaways parsed to games with a
store, filtered by My services, cached with a stale fallback, and served by
nexus-cli --freebies --json. The network seam (freebies._fetch) is always
patched: nothing here touches the network."""

import io
import json
import sys
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
import tests.sandbox  # noqa: E402,F401  (HOME -> a temp dir; before any nexus import)
from nexus import freebies, net  # noqa: E402

NOW = datetime(2026, 12, 2, 12, 0, tzinfo=timezone.utc).timestamp()


def raw(id=1, title='Game One', platforms='PC, Epic Games Store', end='2026-12-05 15:00:00',
        worth='$14.99', url='https://www.gamerpower.com/open/game-one', type='Game', **kw):
    return {'id': id, 'title': title, 'worth': worth, 'thumbnail': 'https://x.test/t.jpg',
            'image': 'https://x.test/i.jpg', 'open_giveaway_url': url, 'type': type,
            'platforms': platforms, 'end_date': end, 'status': 'Active', **kw}


class Parse(unittest.TestCase):
    def test_games_only_with_store_worth_end_and_claim_url(self):
        got = freebies.parse([raw(), raw(2, 'A DLC', type='DLC'),
                              raw(3, 'Loot', type='Early Access')])
        self.assertEqual([g['title'] for g in got], ['Game One'])
        g = got[0]
        self.assertEqual((g['id'], g['store'], g['store_label'], g['worth'], g['url']),
                         (1, 'epic', 'Epic', '$14.99',
                          'https://www.gamerpower.com/open/game-one'))
        self.assertEqual(g['ends_at'],
                         datetime(2026, 12, 5, 15, 0, tzinfo=timezone.utc).timestamp())
        self.assertEqual(g['image'], 'https://x.test/i.jpg')

    def test_platform_string_maps_to_services(self):
        def store(p):
            got = freebies.parse([raw(platforms=p)])
            return got[0]['store'] if got else None
        self.assertEqual(store('PC, Epic Games Store'), 'epic')
        self.assertEqual(store('PC, Steam'), 'steam')
        self.assertEqual(store('PC, GOG'), 'gog')
        self.assertEqual(store('PC, Itch.io'), 'itch')
        self.assertEqual(store('PC, DRM-Free'), 'drmfree')
        self.assertEqual(store('PC, GOG, DRM-Free'), 'gog')     # the badge follows the order
        self.assertIsNone(store('PC'))                           # no known store: dropped
        self.assertIsNone(store('PC, Xbox One'))

    def test_end_date_na_and_expired(self):
        got = freebies.parse([raw(1, end='N/A', worth='N/A'),
                              raw(2, end='2026-12-01 10:00:00')])
        self.assertEqual([g['id'] for g in got], [1, 2])         # parse keeps what it was given
        self.assertIsNone(got[0]['ends_at'])
        self.assertIsNone(got[0]['worth'])
        self.assertEqual([g['id'] for g in freebies.current(got, now=NOW)], [1])

    def test_non_https_url_dropped(self):
        got = freebies.parse([raw(1, url='http://www.gamerpower.com/x'), raw(2, url='')])
        self.assertEqual(got, [])

    def test_missing_claim_url_falls_back_to_the_gamerpower_page(self):
        page = 'https://www.gamerpower.com/some-game-giveaway'
        for bad in ('https://www.gamerpower.com/open/n-a', 'https://www.gamerpower.com/open/n-a/',
                    '', 'N/A', None):
            got = freebies.parse([raw(1, url=bad, gamerpower_url=page)])
            self.assertEqual([g['url'] for g in got], [page], bad)
        self.assertEqual(freebies.parse([raw(1, url='N/A')]), [])
        # live 2026-12-02: both links were the placeholder ("/open/n-a", "/n-a")
        self.assertEqual(freebies.parse([raw(1, url='https://www.gamerpower.com/open/n-a',
                                             gamerpower_url='https://www.gamerpower.com/n-a')]), [])
        self.assertEqual(freebies.parse([raw(1, url='', gamerpower_url='http://x.test/a')]), [])
        ok = freebies.parse([raw(1, gamerpower_url=page)])
        self.assertEqual(ok[0]['url'], 'https://www.gamerpower.com/open/game-one')

    def test_titles_lose_the_store_and_giveaway_suffixes(self):
        for title, want in (("Bread and Fred (Epic Games) Giveaway", "Bread and Fred"),
                            ("Ba Bị (itch.io) Giveaway", "Ba Bị"),
                            ("Mysterious House (IndieGala) Giveaway", "Mysterious House"),
                            ("Overclocked: A History of Violence (GOG)",
                             "Overclocked: A History of Violence"),
                            ("Dwarven Realms (Steam) Key Giveaway", "Dwarven Realms"),
                            ("Plain Game", "Plain Game"),
                            ("Doom (2016)", "Doom (2016)"),
                            ("Giveaway", "Giveaway")):
            got = freebies.parse([raw(1, title)])
            self.assertEqual(got[0]['title'], want, title)

    def test_junk_rows_are_skipped(self):
        self.assertEqual(freebies.parse([None, 'x', {'id': 'a'}, raw()])[0]['id'], 1)
        self.assertEqual(freebies.parse({'status': 0}), [])


class Filter(unittest.TestCase):
    def test_any_ticked_service_matches(self):
        items = freebies.parse([raw(1), raw(2, platforms='PC, Steam'),
                                raw(3, platforms='PC, GOG, DRM-Free')])
        ids = lambda s: [g['id'] for g in freebies.filter_services(items, s)]  # noqa: E731
        self.assertEqual(ids(['epic']), [1])
        self.assertEqual(ids(['steam', 'gog']), [2, 3])
        self.assertEqual(ids(['drmfree']), [3])        # a DRM-free tick matches a GOG game too
        self.assertEqual(ids([]), [])


class ByStore(unittest.TestCase):
    def test_one_group_per_ticked_store_in_service_order(self):
        """w-200: each game once, under its first ticked store; stores in the
        usual order; an empty or unticked store is left out."""
        items = freebies.parse([raw(1, platforms='PC, Steam'), raw(2),
                                raw(3, platforms='PC, GOG, DRM-Free'), raw(4)])
        keys = lambda s: [(k, [g['id'] for g in gs])           # noqa: E731
                          for k, gs in freebies.by_store(items, s)]
        self.assertEqual(keys(freebies.SERVICES),
                         [('epic', [2, 4]), ('steam', [1]), ('gog', [3])])
        self.assertEqual(keys(['drmfree', 'steam']), [('steam', [1]), ('drmfree', [3])])
        self.assertEqual(keys([]), [])


class EndsLabel(unittest.TestCase):
    def test_days_hours_today_and_none(self):
        lab = lambda d: freebies.ends_label({'ends_at': NOW + d}, now=NOW)  # noqa: E731
        self.assertEqual(lab(2 * 86400 + 3600), "ends in 2d")
        self.assertEqual(lab(5 * 3600 + 60), "ends in 5h")
        self.assertEqual(lab(600), "ends today")
        self.assertEqual(freebies.ends_label({'ends_at': None}, now=NOW), "")
        self.assertEqual(lab(-5), "")


class Cache(unittest.TestCase):
    def setUp(self):
        self.addCleanup(freebies.clear_cache)
        freebies.clear_cache()
        self.calls = 0

    def fetch(self, rows=None, exc=None):
        def f():
            self.calls += 1
            if exc:
                raise exc
            return rows if rows is not None else [raw()]
        return mock.patch.object(freebies, '_fetch', side_effect=f)

    def test_fresh_copy_skips_fetch(self):
        with self.fetch():
            first = freebies.load(now=NOW)
            again = freebies.load(now=NOW + 60)
        self.assertEqual(self.calls, 1)
        self.assertEqual([g['title'] for g in again['items']], ['Game One'])
        self.assertFalse(again['stale'])
        self.assertIsNone(again['error'])
        self.assertEqual(first['fetched_at'], again['fetched_at'])
        with self.fetch():                                  # past 2 h: fetched again
            freebies.load(now=NOW + 3 * 3600)
        self.assertEqual(self.calls, 2)
        with self.fetch():
            freebies.load(now=NOW + 3 * 3600 + 5, refresh=True)
        self.assertEqual(self.calls, 3)

    def test_outage_serves_last_copy_flagged(self):
        with self.fetch():
            freebies.load(now=NOW)
        with self.fetch(exc=net.NetError('down')):
            res = freebies.load(now=NOW + 3 * 3600)
            self.assertTrue(res['stale'])
            self.assertIn('down', res['error']['message'])
            self.assertEqual(len(res['items']), 1)
            freebies.load(now=NOW + 3 * 3600 + 60)          # not retried within 10 minutes
        self.assertEqual(self.calls, 2)
        with self.fetch(exc=net.NetError('down')):
            freebies.load(now=NOW + 3 * 3600 + 700)         # retried after
        self.assertEqual(self.calls, 3)

    def test_expired_giveaway_dropped_when_served(self):
        with self.fetch([raw(end='2026-12-02 13:00:00')]):
            self.assertEqual(len(freebies.load(now=NOW)['items']), 1)
            self.assertEqual(freebies.load(now=NOW + 7200)['items'], [])   # cached, now over

    def test_429_backs_off_an_hour(self):
        with self.fetch(exc=net.NetError('slow down', 429)):
            freebies.load(now=NOW)
            freebies.load(now=NOW + 1800)
            freebies.load(now=NOW + 1900, refresh=True)     # a forced refresh waits too
            self.assertEqual(self.calls, 1)
            freebies.load(now=NOW + 3700)
        self.assertEqual(self.calls, 2)

    def test_429_follows_retry_after(self):
        with self.fetch(exc=net.NetError('slow down', 429, retry_after=7200)):
            freebies.load(now=NOW)
            freebies.load(now=NOW + 7000, refresh=True)
            self.assertEqual(self.calls, 1)
            freebies.load(now=NOW + 7300)
        self.assertEqual(self.calls, 2)

    def test_retry_after_header_seconds_or_date(self):
        self.assertEqual(net.retry_after({'Retry-After': '120'}, now=NOW), 120)
        self.assertEqual(net.retry_after({'Retry-After': 'Wed, 02 Dec 2026 13:00:00 GMT'},
                                         now=NOW), 3600)
        self.assertIsNone(net.retry_after({'Retry-After': 'soon'}, now=NOW))
        self.assertIsNone(net.retry_after({}, now=NOW))
        self.assertIsNone(net.retry_after(None, now=NOW))

    def test_no_copy_returns_error(self):
        with self.fetch(exc=net.NetError('down')):
            res = freebies.load(now=NOW)
        self.assertEqual(res['items'], [])
        self.assertTrue(res['error'])
        self.assertTrue(res['stale'])
        self.assertIsNone(res['fetched_at'])

    def test_cache_only_never_fetches(self):
        with self.fetch() as f:
            res = freebies.load(now=NOW, cache_only=True)
            f.assert_not_called()
        self.assertEqual(res['items'], [])
        self.assertIsNone(res['fetched_at'])


class Services(unittest.TestCase):
    def test_reads_deals_state_defaults_all_ignores_junk(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            p = Path(d, 'library.json')
            self.assertEqual(freebies.services(p), list(freebies.SERVICES))    # no file
            p.write_text(json.dumps({'deals_state': {'section': 'free'}}))
            self.assertEqual(freebies.services(p), list(freebies.SERVICES))    # never saved
            p.write_text(json.dumps({'deals_state': {'services': ['gog', 'epic', 'nope']}}))
            self.assertEqual(freebies.services(p), ['epic', 'gog'])
            p.write_text(json.dumps({'deals_state': {'services': ['nope', 3]}}))
            self.assertEqual(freebies.services(p), list(freebies.SERVICES))    # junk entries
            p.write_text(json.dumps({'deals_state': {'services': 'epic'}}))
            self.assertEqual(freebies.services(p), list(freebies.SERVICES))    # junk
            p.write_text('{nope')
            self.assertEqual(freebies.services(p), list(freebies.SERVICES))
            p.write_text(json.dumps({'deals_state': {'services': []}}))
            self.assertEqual(freebies.services(p), [])                # all unticked is real


class Cli(unittest.TestCase):
    def setUp(self):
        self.addCleanup(freebies.clear_cache)
        freebies.clear_cache()

    def run_cli(self, *argv, rows=None):
        from nexus import cli
        out = io.StringIO()
        with mock.patch.object(freebies, '_fetch', return_value=rows or [raw(end='2099-12-31 00:00:00')]) as f, \
                mock.patch.object(sys, 'argv', ['nexus-cli', *argv]), \
                mock.patch.object(sys, 'stdout', out):
            try:
                cli.main()
            except SystemExit as e:
                self.assertIn(e.code, (0, None))
        return out.getvalue(), f

    def test_freebies_json_shape(self):
        text, f = self.run_cli('--freebies', '--json')
        data = json.loads(text.strip().splitlines()[-1])
        self.assertEqual([g['title'] for g in data['items']], ['Game One'])
        self.assertEqual(data['items'][0]['store'], 'epic')
        self.assertIs(data['stale'], False)
        self.assertIsNone(data['error'])
        self.assertEqual(data['attribution'], 'https://www.gamerpower.com')
        self.assertEqual(data['services'], list(freebies.SERVICES))
        f.assert_called_once()

    def test_plain_output_lists_games(self):
        text, _ = self.run_cli('--freebies')
        self.assertIn('Game One', text)
        self.assertIn('Epic', text)


if __name__ == '__main__':
    unittest.main()
