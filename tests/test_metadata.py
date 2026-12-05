"""Library metadata: Steam store info (trailers, reviews, similar games),
HowLongToBeat, play-session history, duplicates across stores, your own
names and notes. Network calls are mocked; files live in temp dirs."""

import json
import os
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
import tests.sandbox  # noqa: E402,F401  (HOME -> a temp dir; before any nexus import)
from nexus import history, hltb, net, storeinfo  # noqa: E402

APPDETAILS = {'10': {'success': True, 'data': {
    'name': 'Hades', 'short_description': '<b>Defy</b> the god &amp; more',
    'genres': [{'description': 'Action'}], 'developers': ['Supergiant'],
    'release_date': {'date': 'Sep 17, 2020'},
    'metacritic': {'score': 93, 'url': 'https://www.metacritic.com/game/pc/hades'},
    'movies': [{'name': 'Launch', 'thumbnail': 'https://shared.akamai.steamstatic.com/t.jpg',
                'hls_h264': 'https://video.akamai.steamstatic.com/x/hls.m3u8', 'highlight': False},
               {'name': 'Evil', 'hls_h264': 'https://evil.example/x.m3u8'},
               {'name': 'Teaser', 'hls_h264': 'https://video.akamai.steamstatic.com/t.m3u8',
                'highlight': True}],
    'screenshots': [{'path_full': 'https://shared.akamai.steamstatic.com/s.jpg'},
                    {'path_full': 'http://insecure/s.jpg'}]}}}

MORELIKE = """
<a class="similar_grid_capsule"  data-ds-appid="10" href="https://store.steampowered.com/app/10/Hades/">
<a class="similar_grid_capsule" data-ds-appid="250900" data-ds-itemkey="App_250900" href="https://store.steampowered.com/app/250900/The_Binding_of_Isaac_Rebirth/?snr=1">
<a class="similar_grid_capsule" data-ds-appid="250900" href="https://store.steampowered.com/app/250900/Again/">
<a class="similar_grid_capsule" data-ds-appid="1145350" href="https://store.steampowered.com/app/1145350/Hades_II/">
"""


class Store(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        for mod in (storeinfo,):
            p = mock.patch.object(mod, 'CACHE_DIR', Path(self.tmp.name))
            p.start()
            self.addCleanup(p.stop)

    def test_details(self):
        with mock.patch.object(net, 'get', return_value=json.dumps(APPDETAILS).encode()):
            d = storeinfo.details(10)
        self.assertEqual(d['blurb'], 'Defy the god & more')
        self.assertEqual([t['name'] for t in d['trailers']], ['Teaser', 'Launch'])  # highlight 1st
        self.assertEqual(d['screenshots'], ['https://shared.akamai.steamstatic.com/s.jpg'])
        self.assertEqual(d['metacritic']['score'], 93)

    def test_reviews_and_missing_game(self):
        body = {'query_summary': {'review_score_desc': 'Very Positive', 'review_score': 8,
                                  'total_positive': 90, 'total_reviews': 100}}
        with mock.patch.object(net, 'get', return_value=json.dumps(body).encode()):
            self.assertEqual(storeinfo.reviews(10)['percent'], 90)
        with mock.patch.object(net, 'get',
                               return_value=json.dumps({'11': {'success': False}}).encode()):
            self.assertIsNone(storeinfo.details(11))

    def test_morelike(self):
        got = storeinfo.parse_morelike(MORELIKE, 10)
        self.assertEqual([(g['appid'], g['name']) for g in got],
                         [(250900, 'The Binding of Isaac Rebirth'), (1145350, 'Hades II')])


class Hltb(unittest.TestCase):
    ROWS = [{'game_id': 1, 'game_name': 'Hades II', 'comp_main': 100000, 'release_world': 2025},
            {'game_id': 2, 'game_name': 'Hades', 'game_alias': '', 'comp_main': 84960,
             'comp_plus': 175028, 'comp_100': 0, 'release_world': 2020}]

    def test_best_match(self):
        self.assertEqual(hltb.best_match('Hades™', self.ROWS)['game_id'], 2)
        self.assertIsNone(hltb.best_match('Completely Different', self.ROWS))

    def test_lookup_caches_hits_and_failures(self):
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(hltb, 'CACHE_DIR', Path(d)):
            with mock.patch.object(hltb, 'search', return_value=self.ROWS) as s:
                hit = hltb.lookup('Hades')
                hltb.lookup('Hades')
            self.assertEqual(s.call_count, 1)                   # cached
            self.assertEqual((hit['main'], hit['plus'], hit['complete']), (23.6, 48.6, None))
            self.assertEqual(hit['url'], 'https://howlongtobeat.com/game/2')
            with mock.patch.object(hltb, 'search', side_effect=net.NetError('down')):
                self.assertIsNone(hltb.lookup('Other game'))
                self.assertEqual(hltb.lookup('Hades', refresh=True)['main'], 23.6)  # old answer


class History(unittest.TestCase):
    def test_record_load_summary(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d, 'sessions.jsonl')
            today = date(2026, 10, 17)
            t = datetime(2026, 10, 15, 20, 0)
            self.assertFalse(history.record('x', 'nexus', t, t + timedelta(seconds=20),
                                            path=path))           # too short
            for day, mins, slug in ((15, 120, 'hades'), (16, 30, 'hades'), (17, 60, 'celeste'),
                                    (1, 45, 'hades')):
                s = datetime(2026, 10, day, 20, 0)
                history.record(slug, 'steam', s, s + timedelta(minutes=mins), slug.title(),
                               path=path)
            with open(path, 'a') as f:
                f.write('{torn line\n')
            sessions = history.load(path)
            self.assertEqual(len(sessions), 4)
            sm = history.summary(sessions, today)
        y = sm['year']
        self.assertEqual((y['sessions'], y['games'], y['best_streak']), (4, 2, 3))
        self.assertEqual(y['minutes'], 255)
        self.assertEqual(y['longest']['minutes'], 120)
        self.assertEqual(y['top'][0]['slug'], 'hades')
        self.assertEqual(sm['weeks'][-1]['minutes'], 210)       # this week: 15th–17th
        self.assertEqual(len(sm['weeks']), 12)
        self.assertEqual(sm['since'], '2026-10-01')
        # w-91: every session ever, per game (Home's Your save)
        self.assertEqual(sm['by_game'], {'celeste': {'sessions': 1}, 'hades': {'sessions': 3}})
        self.assertEqual(history.summary([], today)['by_game'], {})


    def test_is_session_threshold(self):
        """One rule for play time and sessions.jsonl (w-18): 60 s."""
        self.assertFalse(history.is_session(59))
        self.assertTrue(history.is_session(60))
        with tempfile.TemporaryDirectory() as d:
            path = Path(d, 'sessions.jsonl')
            t = datetime(2026, 10, 15, 20, 0)
            for secs in (45, 59, 60, 90):
                self.assertEqual(history.record('x', 'nexus', t, t + timedelta(seconds=secs),
                                                path=path), history.is_session(secs))
            self.assertEqual(len(history.load(path)), 2)

    def test_current_streak(self):
        """w-63: days in a row up to today, or up to yesterday while today
        has no play yet; a gap ends it."""
        def sess(day):
            s = datetime(2026, 10, day, 20, 0)
            return {'slug': 'x', 'name': 'X', 'start': s.isoformat(), '_start': s,
                    'minutes': 30.0}
        days = [sess(d) for d in (20, 22, 23, 24, 24)]       # 21st missed; two on the 24th
        self.assertEqual(history.current_streak(days, date(2026, 10, 24)), 3)   # today
        self.assertEqual(history.current_streak(days, date(2026, 10, 25)), 3)   # from yesterday
        self.assertEqual(history.current_streak(days, date(2026, 10, 26)), 0)   # a gap
        self.assertEqual(history.current_streak(days, date(2026, 10, 20)), 1)
        self.assertEqual(history.current_streak([], date(2026, 10, 24)), 0)
        self.assertEqual(history.periods(days, date(2026, 10, 25))['current_streak'], 3)

    def test_periods_last_week(self):
        def sess(day, mins, hour=20, month=10):
            s = datetime(2026, month, day, hour, 0)
            return {'slug': 'a', 'name': 'A', 'start': s.isoformat(), '_start': s,
                    'minutes': float(mins)}
        sessions = [sess(5, 5), sess(19, 60, 9), sess(21, 30, 9), sess(21, 120, 20), sess(23, 40),
                    sess(28, 10)]
        now = datetime(2026, 10, 28, 12, 0)                        # Wednesday noon
        lw = history.periods(sessions, date(2026, 10, 28), now)['last_week']
        self.assertEqual(lw['minutes'], 250)                       # Mon 19 .. Sun 25
        self.assertEqual(lw['to_date'], 90)        # up to last Wednesday noon: 60 + 30, not the evening's 120
        early = history.periods(sessions, date(2026, 10, 26), datetime(2026, 10, 26, 8, 0))
        self.assertEqual(early['last_week']['to_date'], 0)         # Monday 8:00 vs last Monday 8:00
        # History that starts after last Monday has nothing fair to compare with.
        self.assertIsNone(history.periods(sessions[1:], date(2026, 10, 28), now)['last_week'])
        self.assertIsNone(history.periods([], date(2026, 10, 28), now)['last_week'])

    def test_periods(self):
        def sess(day, mins, slug, month=10):
            s = datetime(2026, month, day, 20, 0)
            return {'slug': slug, 'name': slug.title(), 'start': s.isoformat(),
                    '_start': s, 'minutes': float(mins)}
        sessions = [sess(26, 60, 'hades'), sess(28, 30, 'celeste'), sess(28, 15, 'hades'),
                    sess(1, 120, 'celeste'), sess(30, 999, 'hades', month=9)]
        p = history.periods(sessions, date(2026, 10, 28))          # a Wednesday
        week, month = p['week'], p['month']
        self.assertEqual((week['start'], len(week['days'])), ('2026-10-26', 7))
        self.assertEqual([d['minutes'] for d in week['days']], [60, 0, 45, 0, 0, 0, 0])
        self.assertEqual((week['minutes'], week['sessions']), (105, 3))
        self.assertEqual([g['slug'] for g in week['games']], ['hades', 'celeste'])
        self.assertEqual((month['start'], len(month['days'])), ('2026-10-01', 31))
        self.assertEqual(month['minutes'], 225)                    # September left out
        self.assertEqual(month['games'][0], {'slug': 'celeste', 'name': 'Celeste',
                                             'minutes': 150})
        self.assertEqual(history.periods([], date(2026, 2, 3))['month']['days'][-1]['date'],
                         '2026-02-28')
        self.assertIn('periods', history.summary(sessions, date(2026, 10, 28)))


try:
    os.environ['QT_QPA_PLATFORM'] = 'offscreen'
    os.environ.setdefault('NEXUS_NO_GAMEPAD', '1')
    from PyQt6.QtWidgets import QApplication
    _app = QApplication.instance() or QApplication([])
    from nexus import gui as nx
except ImportError:
    nx = None


@unittest.skipIf(nx is None, "PyQt6 not available")
class Gui(unittest.TestCase):
    def test_duplicates_keep_one_tile(self):
        games = [{'slug': 'hades', 'display_name': 'Hades', 'source': 'nexus',
                  'umu_gameid': 'umu-1145360'},
                 {'slug': 'steam-1145360', 'display_name': 'Hades', 'source': 'steam',
                  'appid': 1145360, 'installed': False},
                 {'slug': 'heroic-hades', 'display_name': 'Hades', 'source': 'heroic'},
                 {'slug': 'celeste', 'display_name': 'Celeste', 'source': 'steam', 'appid': 1}]
        nx.mark_duplicates(games)
        self.assertNotIn('dup_of', games[0])
        self.assertEqual(games[0]['dup_also'], ['heroic', 'steam'])
        self.assertEqual(games[1]['dup_of'], 'hades')
        self.assertEqual(games[2]['dup_of'], 'hades')               # folded in by name
        self.assertNotIn('dup_of', games[3])
        # An installed Steam copy beats a not-installed repack entry.
        games[0]['installed'], games[1]['installed'] = False, True
        nx.mark_duplicates(games)
        self.assertEqual(games[0]['dup_of'], 'steam-1145360')
        nx.mark_duplicates(games, enabled=False)
        self.assertFalse(any(g.get('dup_of') for g in games))

    def test_duplicates_across_epic_and_steam(self):
        games = [{'slug': 'epic-Fig', 'display_name': 'Hades™', 'source': 'epic',
                  'installed': True},
                 {'slug': 'steam-1145360', 'display_name': 'Hades', 'source': 'steam',
                  'appid': 1145360, 'installed': True, 'playtime_minutes': 5},
                 # A source that knows the Steam appid matches whatever the name.
                 {'slug': 'epic-Owl', 'display_name': 'Control Ultimate Edition',
                  'source': 'epic', 'store_appid': 870780, 'installed': True},
                 {'slug': 'steam-870780', 'display_name': 'Control', 'source': 'steam',
                  'appid': 870780, 'installed': False},
                 {'slug': 'epic-Solo', 'display_name': 'Solo', 'source': 'epic',
                  'installed': True}]
        nx.mark_duplicates(games)
        self.assertEqual(games[0]['dup_of'], 'steam-1145360')       # Steam before Epic
        self.assertEqual(games[1]['dup_also'], ['epic'])
        self.assertEqual(games[3]['dup_of'], 'epic-Owl')            # installed wins
        self.assertNotIn('dup_of', games[4])
        self.assertEqual(nx.SOURCE_LABEL['epic'], 'Epic')

    def test_gog_and_steam_copy_kept_once(self):
        games = [{'slug': 'gog-1000001', 'display_name': 'Sample Lantern', 'source': 'gog',
                  'installed': True},
                 {'slug': 'steam-10', 'display_name': 'Sample Lantern', 'source': 'steam',
                  'appid': 10, 'installed': True},
                 {'slug': 'heroic-gog-1000002', 'display_name': 'Quiet Harbour',
                  'source': 'heroic', 'runner': 'gog', 'app_name': '1000002',
                  'installed': False},
                 {'slug': 'gog-1000002', 'display_name': 'Quiet Harbour', 'source': 'gog',
                  'installed': False}]
        nx.mark_duplicates(games)
        self.assertEqual(games[0]['dup_of'], 'steam-10')            # Steam before GOG
        self.assertEqual(games[1]['dup_also'], ['gog'])
        self.assertEqual(games[2]['dup_of'], 'gog-1000002')         # GOG before Heroic
        self.assertEqual(nx.SOURCE_LABEL['gog'], 'GOG')

    def test_installed_beats_owned_then_nexus_gog_heroic(self):
        def g(slug, source, installed):
            return {'slug': slug, 'display_name': 'Sample Lantern', 'source': source,
                    'installed': installed}
        cases = [((g('h', 'heroic', True), g('o', 'gog', False)), 'h'),   # installed Heroic
                 ((g('h', 'heroic', False), g('o', 'gog', False)), 'o'),  # both owned: GOG
                 ((g('h', 'heroic', True), g('o', 'gog', True)), 'o'),    # both installed: GOG
                 ((g('h', 'heroic', True), g('n', 'nexus', True)), 'n')]  # Nexus first
        for games, kept in cases:
            nx.mark_duplicates(list(games))
            self.assertEqual([x['slug'] for x in games if not x.get('dup_of')], [kept], games)

    def test_about_html_escapes_and_links_only_known_sites(self):
        out = nx.about_html({'blurb': '<script>x</script>', 'genres': ['A'],
                             'url': 'https://store.steampowered.com/app/1/'},
                            {'desc': 'Mixed', 'percent': 60, 'total': 1000},
                            {'main': 6.9, 'plus': None, 'url': 'javascript:alert(1)'})
        self.assertNotIn('<script>', out)
        self.assertNotIn('javascript:', out)
        self.assertIn('main 6.9 h', out)
        self.assertIn('Mixed', out)
        self.assertEqual(nx.about_html(None, None, None), '')
        # What the game page's context block shows already is left out (w-40).
        trimmed = nx.about_html({'blurb': 'B', 'genres': ['RPG'], 'developers': ['D']}, None,
                                {'main': 6.9}, skip=('facts', 'hltb'))
        self.assertIn('B', trimmed)
        self.assertNotIn('RPG', trimmed)
        self.assertNotIn('6.9', trimmed)

    def test_play_rows(self):
        """Play history's This week / This month / All time rows (w-87):
        (name, text, minutes, the most of that list)."""
        games = [{'slug': 'a', 'display_name': 'Alpha', 'playtime_minutes': 60},
                 {'slug': 'b', 'display_name': 'Beta', 'playtime_minutes': 600},
                 {'slug': 'c', 'display_name': 'Never'}]
        hist = {'periods': {'week': {'games': [{'slug': 'a', 'name': 'Alpha', 'minutes': 90}]},
                            'month': {'games': [{'slug': 'b', 'name': 'Beta', 'minutes': 150},
                                                {'slug': 'a', 'name': 'Alpha', 'minutes': 50}]}}}
        rows = nx.play_rows(games, hist)
        self.assertEqual(rows['all'], [('Beta', '10.0 h', 600, 600), ('Alpha', '1.0 h', 60, 600)])
        self.assertEqual([r[0] for r in rows['month']], ['Beta', 'Alpha'])
        self.assertEqual(rows['month'][1][2:], (50, 150))
        self.assertEqual(rows['week'], [('Alpha', '1.5 h', 90, 90)])
        self.assertEqual(nx.play_rows([], None), {'week': [], 'month': [], 'all': []})

    def test_achievement_view(self):
        games = [{'slug': 'a', 'display_name': 'Alpha', 'source': 'steam', 'appid': 1,
                  'achievements': [9, 10]},
                 {'slug': 'b', 'display_name': 'Beta', 'source': 'steam', 'appid': 2,
                  'achievements': [10, 10]},
                 {'slug': 'c', 'display_name': 'Gamma', 'source': 'steam', 'appid': 3,
                  'achievements': [1, 10]},
                 {'slug': 'd', 'display_name': 'Repack', 'achievements': [5, 10]}]
        recent = [{'appid': 1, 'title': 'First steps', 'time': 1_700_000_000},
                  {'appid': 2, 'title': 'Second', 'time': 1_700_000_000}]
        rarest = [{'appid': 1, 'title': 'Needle', 'percent': 0.7},
                  {'appid': 9, 'title': 'Orphan', 'percent': 3.4}]
        v = nx.achievement_view(games, recent, rarest, 6)
        self.assertEqual((v['games'], v['unlocked'], v['complete']), (3, 20, 1))
        self.assertEqual([r[0] for r in v['recent']], ['First steps', 'Second'])
        self.assertTrue(v['recent'][0][1].startswith('Alpha · '))
        self.assertEqual(v['closest'], [('Alpha', '9/10', 9, 10), ('Gamma', '1/10', 1, 10)])
        self.assertEqual(v['rarest'], [('Needle', '0.7% · Alpha'), ('Orphan', '3.4%')])
        short = nx.achievement_view(games, recent, rarest, 1)
        self.assertEqual((len(short['recent']), len(short['closest']), len(short['rarest'])),
                         (1, 1, 1))
        none = nx.achievement_view([{'slug': 'x', 'source': 'steam'}], None, None, 6)
        self.assertEqual((none['games'], none['recent'], none['closest'], none['rarest']),
                         (0, [], [], []))

    def test_play_history_page(self):
        page = nx.PlayHistoryPage()
        page.fill({})
        self.assertFalse(page.body.isVisibleTo(page))
        today = date.today()
        sessions = [{'slug': 'h', 'name': 'Hades', 'start': f"{today}T20:00:00",
                     '_start': datetime.combine(today, datetime.min.time()), 'minutes': 90.0}]
        page.fill(history.summary(sessions, today))
        self.assertTrue(page.body.isVisibleTo(page))
        self.assertEqual(page.t_sessions.value.text(), '1')
        # w-87: the month by day under the year, this week bright.
        self.assertTrue(page.play_sec.isVisibleTo(page))
        month = [b for b in page.play_sec.findChildren(nx.MinuteBars) if b.isVisibleTo(page)
                 and not isinstance(b, nx.WeekBars)]
        self.assertEqual(len(month), 1)
        self.assertIn(today.day - 1, month[0].highlight)
        self.assertFalse(page.empty.isVisibleTo(page))
        page.deleteLater()

    def test_prefs_keep_notes_and_names(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d, 'library.json')
            path.write_text(json.dumps({'notes': {'a': 'left off at boss 3', 'b': '  '},
                                        'overrides': {'c': {'name': 'My name'}, 'd': {}}}))
            with mock.patch.object(nx.LibraryPrefs, 'PATH', path):
                prefs = nx.LibraryPrefs()
                self.assertEqual(prefs.notes, {'a': 'left off at boss 3'})
                self.assertEqual(prefs.overrides, {'c': {'name': 'My name'}})
                self.assertTrue(prefs.controls['dedupe'])
                prefs.notes['e'] = 'x'
                prefs.save()
                self.assertEqual(json.loads(path.read_text())['notes']['e'], 'x')

    def test_menu_offers_local_rename_for_store_games(self):
        keys = [a.key for a in nx.game_actions({'slug': 's', 'source': 'steam', 'appid': 1,
                                                'launcher': 'steam://x', 'store_name': 'S'})]
        self.assertIn('rename-local', keys)
        self.assertIn('rename-reset', keys)
        self.assertNotIn('rename-local', [a.key for a in nx.game_actions(
            {'slug': 'r', 'source': 'nexus', 'launcher': '/x'})])

@unittest.skipIf(nx is None, "PyQt6 not available")
class OverviewModel(unittest.TestCase):
    """The game page's stat tiles (w-132): overview_model() is plain data in a
    fixed order; each section only when its facts exist, words beside colours,
    links only to the sites they name, no Linux section off Linux."""

    INFO = {'store': {'metacritic': {'score': 94},
                      'url': 'https://store.steampowered.com/app/1/'},
            'reviews': {'desc': 'Very Positive', 'percent': 92, 'total': 712345}}
    TIPS = {'protondb': {'tier': 'gold', 'total': 9, 'trending': 'platinum',
                         'url': 'https://www.protondb.com/app/1'},
            'deck': {'deck': 'Verified'},
            'anticheat': {'status': 'Broken', 'anticheats': ['EAC']},
            'pcgw': {'support': {'Ultrawide': 'true', 'HDR': 'hackable', 'Upscaling': 'false'},
                     'url': 'javascript:alert(1)'},
            'hltb': {'url': 'https://evil.example/'}}
    REC = {'length': {'main': 58, 'plus': 90, 'complete': 133, 'source': 'igdb', 'count': 4},
           'releaseText': '24 Feb 2022', 'modes': ['single', 'coop']}

    @staticmethod
    def model(rec=None, store=None, tips=None, game=None, linux=True):
        from nexus.gui.overview import overview_model
        return overview_model(rec, store, tips, game, linux=linux)

    def sections(self, **kw):
        return {s['key']: s['items'] for s in self.model(**kw)}

    def test_full_game_in_fixed_order(self):
        m = self.model(self.REC, self.INFO, self.TIPS, {'playtime_minutes': 744})
        self.assertEqual([s['key'] for s in m],
                         ['players', 'critics', 'length', 'linux', 'pc', 'details', 'links'])
        sec = {s['key']: s['items'] for s in m}
        self.assertEqual(sec['players'], {'value': 92, 'word': 'Very Positive',
                                          'of': 712345, 'tone': 'success'})
        self.assertEqual(sec['critics'], [{'name': 'Metacritic', 'value': 94,
                                           'word': 'Good', 'tone': 'success'}])
        ln = sec['length']
        self.assertEqual((ln['main'], ln['plus'], ln['complete']), (58, 90, 133))
        self.assertAlmostEqual(ln['you'], 12.4)
        self.assertEqual((ln['source'], ln['count']), ('igdb', 4))

    def test_sparse_game_leaves_sections_out(self):
        self.assertEqual(self.model(), [])
        self.assertEqual(set(self.sections(tips={'pcgw': {'support': {'4K': 'true'}}})), {'pc'})
        self.assertEqual(set(self.sections(rec={'year': 2021})), {'details'})
        self.assertEqual(self.sections(rec={'modes': None, 'year': 2021})['details'],
                         [{'release': '2021'}])        # modes unknown: no pills at all
        self.assertIsNone(self.sections(rec={'length': {'main': 5}})['length']['you'])

    def test_linux_section_only_on_linux(self):
        on = self.sections(store=self.INFO, tips=self.TIPS)
        off = self.sections(store=self.INFO, tips=self.TIPS, linux=False)
        self.assertIn('linux', on)
        self.assertNotIn('linux', off)
        tier = on['linux'][0]
        self.assertEqual((tier['tier'], tier['reports'], tier['trending']), ('gold', 9, 'platinum'))
        chips = {c['chip']: c for c in on['linux'][1:]}
        self.assertEqual(chips['deck']['text'], 'Deck Verified')
        self.assertEqual(chips['anticheat']['tone'], 'danger')
        self.assertIn('EAC', chips['anticheat']['text'])
        self.assertIn('broken', chips['anticheat']['text'])
        self.assertNotIn('protondb', str(off['links']).lower())     # no ProtonDB link either
        # The library's tier is used until the tips have one
        got = self.sections(game={'protondb': 'silver'})
        self.assertEqual(got['linux'][0]['tier'], 'silver')

    def test_score_tone_and_words(self):
        from nexus.gui.overview import critic_word, score_tone
        self.assertEqual([score_tone(v) for v in (100, 66, 65, 33, 32, 0)],
                         ['success', 'success', 'warning', 'warning', 'danger', 'danger'])
        self.assertEqual([critic_word(v) for v in (94, 66, 50, 33, 10)],
                         ['Good', 'Good', 'Mixed', 'Mixed', 'Poor'])
        low = self.sections(store={'reviews': {'desc': 'Mixed', 'percent': 50, 'total': 3}})
        self.assertEqual(low['players']['tone'], 'warning')       # 66/33, not 70

    def test_players_tone_follows_steams_own_word(self):
        def players(desc, pct):
            return self.sections(store={'reviews': {'desc': desc, 'percent': pct,
                                                    'total': 5}})['players']
        self.assertEqual(players('Mixed', 68)['tone'], 'warning')    # not green at 68 %
        self.assertEqual(players('Mostly Positive', 75)['tone'], 'success')
        self.assertEqual(players('Overwhelmingly Positive', 97)['tone'], 'success')
        self.assertEqual(players('Mostly Negative', 30)['tone'], 'danger')
        self.assertEqual(players('Very Negative', 10)['tone'], 'danger')
        self.assertEqual(players('', 40)['tone'], 'warning')         # no word: the score decides
        only = players('Mixed', None)                                  # a word alone still shows
        self.assertEqual((only['value'], only['word'], only['tone']), (None, 'Mixed', 'warning'))
        self.assertNotIn('players', self.sections(store={'reviews': {'total': 5}}))

    def test_pc_values_have_a_word_and_a_glyph(self):
        from nexus.gui.gameinfo import PCGW_COLORS, PCGW_WORDS
        self.assertEqual(set(PCGW_COLORS), set(PCGW_WORDS))       # every value has both
        for value, word in PCGW_WORDS.items():
            items = self.sections(tips={'pcgw': {'support': {'Upscaling': value}}})['pc']
            self.assertEqual((items[0]['name'], items[0]['word']), ('Upscaling', word), value)
            self.assertIn(items[0]['glyph'], ('check', 'wrench', 'close'), value)
        items = self.sections(tips={'pcgw': {'support': {'Mods': 'odd'}}})['pc']
        self.assertEqual(items[0]['word'], 'odd')                  # an unknown value shows as is
        many = {str(i): 'true' for i in range(9)}
        self.assertEqual(len(self.sections(tips={'pcgw': {'support': many}})['pc']), 5)

    def test_metacritic_falls_back_to_the_facts_index(self):
        store = {'store': {'metacritic': {'score': 80}}}
        score = lambda **kw: self.sections(**kw)['critics'][0]['value']
        self.assertEqual(score(rec={'metacritic': 91}, store=store), 80)    # the store wins
        self.assertEqual(score(rec={'metacritic': 91}), 91)
        self.assertNotIn('critics', self.sections(rec={'metacritic': True}))  # bool is no score
        self.assertEqual(self.sections(rec={'metacritic': 20})['critics'][0]['word'], 'Poor')

    def test_critics_badges_in_fixed_order_with_tones(self):
        store = {'store': {'metacritic': {'score': 28}}}
        got = self.sections(rec={'igdbRating': 94, 'igdbRatingCount': 40}, store=store)['critics']
        self.assertEqual([(c['name'], c['value'], c['tone'], c['word']) for c in got],
                         [('Metacritic', 28, 'danger', 'Poor'), ('IGDB', 94, 'success', 'Good')])
        amber = self.sections(rec={'igdbRating': 58, 'igdbRatingCount': 5})['critics']
        self.assertEqual((len(amber), amber[0]['name'], amber[0]['tone']), (1, 'IGDB', 'warning'))

    def test_igdb_needs_three_critics(self):
        self.assertNotIn('critics', self.sections(rec={'igdbRating': 90, 'igdbRatingCount': 2}))
        self.assertNotIn('critics', self.sections(rec={'igdbRating': 90}))
        self.assertNotIn('critics', self.sections(rec={'igdbRating': True, 'igdbRatingCount': 9}))
        one = self.sections(rec={'metacritic': 91, 'igdbRating': 90, 'igdbRatingCount': 2})
        self.assertEqual([c['name'] for c in one['critics']], ['Metacritic'])

    LOGO = 'https://images.igdb.com/igdb/image/upload/t_logo_med/abc123.png'
    CREDITS = {'developers': ['Lantern Forge Studios, Inc.'],
               'publishers': ['Harbor Light Games Entertainment'],
               'studios': [{'name': 'Lantern Forge Studios', 'role': 'developer',
                            'logo': LOGO, 'igdbId': 7}]}
    COUNTS = {'dev:lantern forge studios': 3, 'pub:harbor light games entertainment': 1}

    def studio(self, rec, counts=None):
        from nexus.gui.overview import overview_model
        got = {s['key']: s['items'] for s in overview_model(rec, None, None, None,
                                                            studio_counts=counts)}
        return got.get('studio')

    def test_studio_rows_developer_and_publisher(self):
        rows = self.studio(self.CREDITS, self.COUNTS)
        self.assertEqual([(r['role'], r['name'], r['key'], r['n']) for r in rows], [
            ('developer', 'Lantern Forge Studios, Inc.', 'dev:lantern forge studios', 3),
            ('publisher', 'Harbor Light Games Entertainment',
             'pub:harbor light games entertainment', 1)])
        self.assertEqual([r['logo'] for r in rows], [self.LOGO, None])
        self.assertEqual([r['initials'] for r in rows], ['LF', 'HL'])
        self.assertEqual([r['open'] for r in rows], [True, False])    # a page needs 2 games

    def test_studio_tile_sits_after_details_before_links(self):
        from nexus.gui.overview import ORDER
        self.assertEqual(ORDER[-3:], ('details', 'studio', 'links'))
        m = self.model({**self.REC, **self.CREDITS}, self.INFO, self.TIPS, {})
        keys = [s['key'] for s in m]
        self.assertEqual(keys[keys.index('details'):], ['details', 'studio', 'links'])

    def test_studio_publisher_same_as_developer_is_one_row(self):
        rec = {'developers': ['Moss Cart Games'], 'publishers': ['Moss Cart Games Ltd.']}
        rows = self.studio(rec)
        self.assertEqual([(r['role'], r['both']) for r in rows], [('developer', True)])
        rows = self.studio({**rec, 'publishers': ['Moss Cart Games', 'Harbor Light Games']})
        self.assertEqual([(r['role'], r['name']) for r in rows],
                         [('developer', 'Moss Cart Games'), ('publisher', 'Harbor Light Games')])
        self.assertFalse(rows[0]['both'])

    def test_studio_missing_publisher_or_developer(self):
        self.assertEqual([r['role'] for r in self.studio({'developers': ['Moss Cart Games']})],
                         ['developer'])
        self.assertEqual([r['role'] for r in self.studio({'publishers': ['Harbor Light']})],
                         ['publisher'])
        self.assertIsNone(self.studio({'developers': [], 'publishers': None}))
        self.assertIsNone(self.studio({'developers': [7, ''], 'studios': []}))

    def test_studio_no_counts_means_no_numbers_and_nothing_opens(self):
        rows = self.studio(self.CREDITS)
        self.assertEqual([(r['n'], r['open']) for r in rows], [(0, False), (0, False)])

    def test_studio_logo_matched_by_name_or_the_only_developer(self):
        studios = [{'name': 'Lantern Forge Studios', 'role': 'developer', 'logo': self.LOGO,
                    'igdbId': 7},
                   {'name': 'Harbor Light Games', 'role': 'publisher',
                    'logo': self.LOGO.replace('abc123', 'pub456'), 'igdbId': 8}]
        rec = {'developers': ['LANTERN FORGE STUDIOS LTD'], 'studios': studios,
               'publishers': ['Harbor Light Games Inc.']}
        self.assertEqual([r['logo'] for r in self.studio(rec)],
                         [self.LOGO, self.LOGO.replace('abc123', 'pub456')])
        # Steam says another spelling, but there is one developer on both sides
        rec = {'developers': ['Lantern Works'], 'studios': studios[:1]}
        self.assertEqual(self.studio(rec)[0]['logo'], self.LOGO)
        # two developers on Game-db's side and no name match: no guess
        two = studios[:1] + [{**studios[0], 'name': 'Other Hands'}]
        self.assertIsNone(self.studio({'developers': ['Lantern Works'], 'studios': two})[0]['logo'])
        # a logo that is not on IGDB's host never gets through
        bad = [{**studios[0], 'logo': 'https://evil.example/a.png'}]
        self.assertIsNone(self.studio({'developers': ['Lantern Forge Studios'],
                                       'studios': bad})[0]['logo'])

    def test_studio_credits_is_what_the_chips_use(self):
        from nexus.gui.overview import studio_credits
        rec = {'developers': ['A One', 'B Two'], 'publishers': ['A One Ltd', 'C Three']}
        got = studio_credits(rec)
        self.assertEqual([(c['role'], c['name']) for c in got],
                         [('dev', 'A One'), ('pub', 'C Three')])
        ok = lambda k: k in ('dev:b two', 'pub:c three')
        self.assertEqual([c['key'] for c in studio_credits(rec, ok, strict=True)],
                         ['dev:b two', 'pub:c three'])
        self.assertEqual([c['key'] for c in studio_credits(rec, lambda k: False, strict=True)], [])
        self.assertEqual([c['key'] for c in studio_credits(rec, lambda k: False)],
                         ['dev:a one', 'pub:c three'])

    def test_links_only_to_own_sites(self):
        links = self.sections(store=self.INFO, tips=self.TIPS)['links']
        self.assertEqual([x['name'] for x in links], ['Steam store', 'ProtonDB'])
        for x in links:
            self.assertTrue(x['url'].startswith(('https://store.steampowered.com/',
                                                 'https://www.protondb.com/')))
        self.assertNotIn('links', self.sections(tips={'hltb': {'url': 'https://evil.example/'}}))

    def test_details_release_and_modes(self):
        d = self.sections(rec=self.REC)['details']
        self.assertEqual(d[0], {'release': '24 Feb 2022'})
        self.assertEqual(d[1]['modes'], [('single', 'Single', True), ('coop', 'Co-op', True),
                                         ('online', 'Online', False), ('local', 'Couch', False)])


if __name__ == '__main__':
    unittest.main()
