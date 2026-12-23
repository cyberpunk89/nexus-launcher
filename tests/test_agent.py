"""The background agent (nexus-cli --agent) and the alerts it sends: who
announces a finished download, who installs a finished torrent, what's
alerted once, and the systemd unit. Nothing runs for real: the torrent
client, systemctl, notify-send and the window's socket are stand-ins."""

import io
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
import tests.sandbox  # noqa: E402,F401  (HOME -> a temp dir; before any nexus import)
from tests.patching import patch_cli  # noqa: E402
from nexus import alerts, features, instance, paths as NX, platform, torrent, watch  # noqa: E402
from nexus import cli  # noqa: E402
from nexus.cli import agent as A  # noqa: E402
from tests.oskind import IS_WINDOWS  # noqa: E402


def wish(appid, title, **price):
    return {'appid': appid, 'title': title, 'price': {'currentStr': '€10', **price}}


class Alerts(unittest.TestCase):
    def setUp(self):
        alerts.STATE.unlink(missing_ok=True)
        self.addCleanup(alerts.STATE.unlink, missing_ok=True)
        self.s = {'atl': True, 'sale': True, 'sale_min_cut': 50, 'fitgirl': True,
                  'repack_updates': True, 'proton': True}

    def test_first_check_only_records_then_each_comes_once(self):
        items = alerts.deal_alerts([wish(1, 'One', atHistoricalLow=True, cutPct=40)], self.s)
        self.assertEqual(alerts.fresh('atl', items['atl'], self.s), [])     # primed
        self.assertEqual(alerts.fresh('atl', items['atl'], self.s), [])     # known
        more = alerts.deal_alerts([wish(1, 'One', atHistoricalLow=True, cutPct=40),
                                   wish(2, 'Two', atHistoricalLow=True, onSale=True)], self.s)
        self.assertEqual([i['title'] for i in alerts.fresh('atl', more['atl'], self.s)],
                         ['Two'])

    def test_a_sale_that_ended_alerts_again_next_time(self):
        low = alerts.deal_alerts([wish(1, 'One', atHistoricalLow=True, cutPct=40)], self.s)
        alerts.fresh('atl', [], self.s)                                      # primed, empty
        self.assertEqual(len(alerts.fresh('atl', low['atl'], self.s)), 1)
        alerts.fresh('atl', [], self.s)                                      # sale over
        self.assertEqual(len(alerts.fresh('atl', low['atl'], self.s)), 1)    # back again

    def test_full_price_lows_and_small_sales_are_not_news(self):
        got = alerts.deal_alerts([wish(1, 'New game', atHistoricalLow=True),
                                  wish(2, 'Small', onSale=True, cutPct=20),
                                  wish(3, 'Big', onSale=True, cutPct=60)], self.s)
        self.assertEqual(got['atl'], [])
        self.assertEqual([i['title'] for i in got['sale']], ['Big'])
        self.assertEqual(alerts.deal_alerts([wish(3, 'Big', onSale=True, cutPct=60)],
                                            dict(self.s, sale=False))['sale'], [])

    def test_a_kind_switched_off_records_without_alerting(self):
        alerts.fresh('proton', [], self.s)
        off = dict(self.s, proton=False)
        self.assertEqual(alerts.fresh('proton', alerts.proton_alerts('GE-Proton11-11', True),
                                      off), [])
        # Switched back on: that release was already recorded.
        self.assertEqual(alerts.fresh('proton', alerts.proton_alerts('GE-Proton11-11', True),
                                      self.s), [])
        self.assertEqual(alerts.proton_alerts('GE-Proton11-11', False), [])

    def test_another_wishlist_source_is_recorded_first(self):
        """w-292: from Game-db to the Steam wishlist (or a key that brings the
        lows) every sale there already is would look new."""
        low = [wish(1, 'One', atHistoricalLow=True, cutPct=40, historicalLowStr='€10')]
        more = low + [wish(2, 'Two', atHistoricalLow=True, cutPct=50, historicalLowStr='€10')]
        got = lambda src, items: {'source': src, 'items': items, 'error': ''}   # noqa: E731
        new = lambda *a: [i['title'] for i in alerts.fresh_deals(got(*a), self.s)]  # noqa: E731
        alerts.fresh('atl', [], self.s)                     # an older version primed it, empty
        self.assertEqual(new('steam-lows', low), [])
        self.assertEqual(new('steam-lows', more), ['Two'])
        self.assertEqual(new('steam-lows', more), [])
        self.assertEqual(new('gamedb', more + [wish(3, 'Three', atHistoricalLow=True, cutPct=9)]), [])

    def test_a_day_without_the_lows_changes_nothing(self):
        """IsThereAnyDeal down: the sales still come, no low is forgotten or
        sent again, and the next new low is still told."""
        s = dict(self.s, sale=True, sale_min_cut=50)
        low = lambda i, t: wish(i, t, atHistoricalLow=True, cutPct=20, historicalLowStr='€5')  # noqa: E731
        got = lambda src, items: {'source': src, 'items': items, 'error': ''}   # noqa: E731
        new = lambda *a: [i['title'] for i in alerts.fresh_deals(got(*a), s)]   # noqa: E731
        new('steam-lows', [low(1, 'One')])
        self.assertEqual(new('steam', [wish(1, 'One', cutPct=20)]), [])
        self.assertEqual(new('steam', [wish(1, 'One', cutPct=20),
                                       wish(2, 'Two', onSale=True, cutPct=80)]), ['Two'])
        self.assertEqual(new('steam-lows', [low(1, 'One'), low(3, 'Three'),
                                            wish(2, 'Two', onSale=True, cutPct=80)]), ['Three'])

    def test_a_wishlist_that_cannot_be_read_forgets_nothing(self):
        low = {'source': 'gamedb', 'error': '',
               'items': [wish(1, 'One', atHistoricalLow=True, cutPct=40)]}
        alerts.fresh_deals(low, self.s)
        for failed in (None, {'source': 'gamedb', 'items': None, 'error': 'offline'}):
            self.assertEqual(alerts.fresh_deals(failed, self.s), [])
        self.assertEqual(alerts.fresh_deals(low, self.s), [])       # still known

    def _steam(self, answer, s=None, key=None):
        from nexus import gamedb, localdeals
        with mock.patch.object(gamedb, 'configured', return_value=False), \
                mock.patch.object(localdeals, 'available', return_value=True), \
                mock.patch.object(localdeals, 'itad_key', return_value=key), \
                mock.patch.object(localdeals, 'summary', return_value=answer) as asked:
            return alerts.wishlist(s or self.s), asked

    def test_without_game_db_the_steam_wishlist_answers(self):
        sale = wish(1, 'One', onSale=True, cutPct=60)
        ok = {'data': {'wishlist': [sale]}, 'fetched_at': 1.0, 'error': None, 'partial': None}
        self.assertEqual(self._steam(ok)[0], {'source': 'steam', 'items': [sale], 'error': ''})
        lows = {**ok, 'data': {'wishlist': [wish(1, 'One', historicalLowStr='€5')]}}
        self.assertEqual(self._steam(lows)[0]['source'], 'steam-lows')
        for bad in ({**ok, 'error': {'kind': 'private', 'message': 'private'}},
                    {**ok, 'partial': {'loaded': 3, 'total': 90}},      # more to come
                    {**ok, 'fetched_at': None, 'data': {}}):
            self.assertIsNone(self._steam(bad)[0]['items'], bad)
        done = {**ok, 'partial': {'loaded': 90, 'total': 90}}
        self.assertEqual(self._steam(done)[0]['items'], [sale])

    def test_steam_is_not_asked_when_nothing_could_alert(self):
        """Steam's prices say nothing about lows: without the sale alert or a
        key there is no reason to ask."""
        ok = {'data': {'wishlist': []}, 'fetched_at': 1.0, 'error': None, 'partial': None}
        lows_only = dict(self.s, sale=False)
        got, asked = self._steam(ok, lows_only)
        self.assertIsNone(got)
        asked.assert_not_called()
        self.assertEqual(self._steam(ok, lows_only, key='k')[0]['items'], [])
        self.assertIsNone(self._steam(ok, dict(lows_only, atl=False), key='k')[0])

    def test_fitgirl_matches_are_already_new(self):
        news = [{'appid': '7', 'title': 'Hades', 'slug': 'hades'}]
        self.assertEqual(len(alerts.fresh('fitgirl', alerts.fitgirl_alerts(news), self.s,
                                          prime=False)), 1)
        self.assertEqual(alerts.fresh('fitgirl', alerts.fitgirl_alerts(news), self.s,
                                      prime=False), [])

    def test_many_of_a_kind_become_one_push(self):
        new = [{'key': f'atl:{n}', 'kind': 'atl', 'title': f'G{n}', 'text': f'G{n} low'}
               for n in range(5)] + [{'key': 'proton:x', 'kind': 'proton', 'title': 'x',
                                      'text': 'x is out'}]
        sent, desk = [], []
        with mock.patch('nexus.notify.settings', return_value={'ntfy': 'https://n/t'}), \
                mock.patch('nexus.notify.configured', return_value=True), \
                mock.patch('nexus.notify.push',
                           side_effect=lambda t, b, ok, s: sent.append((t, b)) or []), \
                mock.patch.object(platform, 'notify_local',
                                  side_effect=lambda t, b: desk.append((t, b))):
            self.assertEqual(alerts.deliver(new, desktop=True), [])
        self.assertEqual(sent, [("5 wishlist games are at their all-time low",
                                 "G0, G1, G2, G3, G4"), ("Nexus", "x is out")])
        self.assertEqual(desk, sent)                    # the same, on the desktop
        self.assertEqual(alerts.messages(new), sent)

    def test_a_failing_desktop_notification_is_reported(self):
        new = [{'key': 'proton:x', 'kind': 'proton', 'title': 'x', 'text': 'x is out'}]
        with mock.patch('nexus.notify.configured', return_value=False), \
                mock.patch.object(platform, 'notify_local', side_effect=OSError("no shell")):
            self.assertEqual(alerts.deliver(new, desktop=True),
                             ["desktop notification: no shell"])
            self.assertEqual(alerts.deliver(new, desktop=False), [])

    def test_settings_from_config(self):
        from nexus.paths import CONFIG_PATH
        CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
        old = CONFIG_PATH.read_text() if CONFIG_PATH.exists() else None
        self.addCleanup(lambda: CONFIG_PATH.write_text(old) if old is not None
                        else CONFIG_PATH.unlink(missing_ok=True))
        CONFIG_PATH.write_text('[alerts]\nproton = false\nsale_min_cut = 30\n')
        s = alerts.settings()
        self.assertEqual((s['proton'], s['atl'], s['sale'], s['sale_min_cut']),
                         (False, True, True, 30))

    # ── free games (GamerPower), from nexus.freebies ──

    @staticmethod
    def free(id, title, store='epic', ends=4 * 86400, **kw):
        import time
        from nexus import freebies
        return {'id': id, 'title': title, 'store': store, 'stores': [store],
                'store_label': freebies.LABEL[store], 'worth': None, 'image': None,
                'url': 'https://www.gamerpower.com/x', 'ends_at': time.time() + ends, **kw}

    def test_free_off_by_default(self):
        from nexus.paths import CONFIG_PATH
        CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
        old = CONFIG_PATH.read_text() if CONFIG_PATH.exists() else None
        self.addCleanup(lambda: CONFIG_PATH.write_text(old) if old is not None
                        else CONFIG_PATH.unlink(missing_ok=True))
        CONFIG_PATH.write_text('')
        self.assertIs(alerts.settings()['free'], False)
        CONFIG_PATH.write_text('[alerts]\nfree = "yes"\n')
        self.assertIs(alerts.settings()['free'], False)
        CONFIG_PATH.write_text('[alerts]\nfree = true\n')
        self.assertIs(alerts.settings()['free'], True)
        self.assertIn('free', alerts.KINDS)
        self.assertNotIn('free', alerts.TRANSIENT)

    def test_free_first_check_records_then_one_per_giveaway(self):
        s = dict(self.s, free=True)
        one = [self.free(1, 'Game One')]
        self.assertEqual(alerts.fresh('free', alerts.free_alerts(one, ['epic']), s), [])
        self.assertEqual(alerts.fresh('free', alerts.free_alerts(one, ['epic']), s), [])
        two = one + [self.free(2, 'Game Two', 'gog')]
        got = alerts.fresh('free', alerts.free_alerts(two, ['epic', 'gog']), s)
        self.assertEqual([(i['key'], i['kind']) for i in got], [('free:2', 'free')])
        self.assertRegex(got[0]['text'], r'^New free game on GOG: Game Two \(ends \w{3}\)$')
        self.assertEqual(alerts.fresh('free', alerts.free_alerts(two, ['epic', 'gog']), s), [])

    def test_free_switched_off_records_without_alerting(self):
        off = dict(self.s, free=False)
        alerts.fresh('free', [], off)
        got = alerts.free_alerts([self.free(1, 'G')], ['epic'])
        self.assertEqual(alerts.fresh('free', got, off), [])
        self.assertEqual(alerts.fresh('free', got, dict(self.s, free=True)), [])   # known now

    def test_expired_or_unticked_service_never_alerts(self):
        items = [self.free(1, 'Gone', ends=-60), self.free(2, 'Steam one', 'steam'),
                 self.free(3, 'No end', ends_at=None)]
        got = alerts.free_alerts(items, ['epic', 'steam'])
        self.assertEqual([i['key'] for i in got], ['free:2', 'free:3'])
        self.assertEqual([i['key'] for i in alerts.free_alerts(items, ['epic'])], ['free:3'])
        self.assertEqual(alerts.free_alerts(items, []), [])
        self.assertTrue(alerts.free_alerts(items[2:], ['epic'])[0]['text'].endswith('Epic: No end'))

    def test_free_grouped_past_GROUP(self):
        new = alerts.free_alerts([self.free(n, f'G{n}') for n in range(alerts.GROUP + 1)],
                                 ['epic'])
        msgs = alerts.messages(new)
        self.assertEqual(len(msgs), 1)
        self.assertEqual(msgs[0][0], f"{alerts.GROUP + 1} new free games on your services")


class Claims(unittest.TestCase):
    def setUp(self):
        torrent.TRACKED.unlink(missing_ok=True)
        self.addCleanup(torrent.TRACKED.unlink, missing_ok=True)

    def test_only_the_first_caller_installs(self):
        torrent.save_tracked({'a' * 40: {'name': 'G', 'auto_install': True, 'installed': False}})
        results = []
        threads = [threading.Thread(target=lambda: results.append(
            torrent.claim_install('a' * 40))) for _ in range(6)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(sorted(results), [False] * 5 + [True])
        self.assertTrue(torrent.load_tracked()['a' * 40]['install_started'])
        self.assertFalse(torrent.claim_install('b' * 40))           # not ours

    def test_watch_announces_a_folder_once_across_watchers(self):
        watch.STATE.unlink(missing_ok=True)
        self.addCleanup(watch.STATE.unlink, missing_ok=True)
        c = {'path': '/r/G', 'name': 'G', 'fingerprint': 'f', 'size_bytes': 5,
             'complete': True, 'installed': False, 'update_for': None}
        with watch.edit_seen() as box:
            box['seen'] = []
        got = []
        for sizes in ({'/r/G': 5}, {'/r/G': 5}):              # two watchers, both stable
            with watch.edit_seen() as box:
                ready, box['seen'], waiting = watch.triage([c], box['seen'], sizes, set())
            got += ready
        self.assertEqual(len(got), 1)


class Lock(unittest.TestCase):
    def test_one_agent_at_a_time_and_the_probe_sees_it(self):
        self.assertFalse(instance.agent_running())
        fh = A._take_lock()
        self.assertIsNotNone(fh)
        try:
            self.assertTrue(instance.agent_running())
            r = subprocess.run([sys.executable, '-c',
                                'import sys; sys.path.insert(0, %r);'
                                'from nexus.cli import agent;'
                                'print(agent._take_lock() is None)' % str(REPO)],
                               capture_output=True, text=True, timeout=30)
            self.assertEqual(r.stdout.strip(), 'True', r.stderr)
        finally:
            fh.close()
        self.assertFalse(instance.agent_running())


def one_listener(folder: str):
    """A stand-in window: (address, accept) where accept() takes one
    connection and returns what it sent. A Unix socket; on Windows a named
    pipe, which is what QLocalServer listens on there."""
    if IS_WINDOWS:
        import _winapi
        name = f'nexus-test-{os.getpid()}'
        h = _winapi.CreateNamedPipe(
            '\\\\.\\pipe\\' + name, _winapi.PIPE_ACCESS_INBOUND,
            _winapi.PIPE_WAIT,          # byte type and read mode are 0
            1, 65536, 65536, 0, _winapi.NULL)

        def accept():
            try:
                _winapi.ConnectNamedPipe(h, False)
                return _winapi.ReadFile(h, 65536)[0]
            finally:
                _winapi.CloseHandle(h)
        return name, accept
    path = str(Path(folder, 's.sock'))
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(path)
    srv.listen(1)

    def accept():
        try:
            conn, _ = srv.accept()
            with conn:
                return conn.recv(65536)
        finally:
            srv.close()
    return path, accept


class Forward(unittest.TestCase):
    def test_forward_reaches_a_listening_window(self):
        with tempfile.TemporaryDirectory() as d:
            address, accept = one_listener(d)
            got = []
            t = threading.Thread(target=lambda: got.append(accept()))
            t.start()
            with mock.patch.object(instance, 'INSTANCE', address):
                self.assertTrue(instance.forward(['--agent-ready', '{}']))
            t.join(5)
            self.assertEqual(json.loads(got[0]), {'argv': ['--agent-ready', '{}']})
            with mock.patch.object(instance, 'INSTANCE', address):
                self.assertFalse(instance.forward(['x']))            # nobody listening
                self.assertFalse(instance.window_running())


class AgentTasks(unittest.TestCase):
    def setUp(self):
        torrent.TRACKED.unlink(missing_ok=True)
        self.addCleanup(torrent.TRACKED.unlink, missing_ok=True)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.folder = Path(self.tmp.name, 'Game [FitGirl Repack]')
        self.folder.mkdir()
        torrent.save_tracked({'c' * 40: {'name': 'Game', 'auto_install': True,
                                         'installed': False}})
        self.row = {'hash': 'c' * 40, 'name': 'Game', 'path': str(self.folder), 'done': True,
                    'tracked': True, 'auto_install': True, 'installed': False}
        self.agent = A.Agent(Path(self.tmp.name))
        self.new_games = True

    def _torrents(self, forwarded: bool):
        spawned, sent = [], []
        with mock.patch.object(torrent, 'settings', return_value={'client': 'transmission'}), \
                mock.patch.object(torrent, 'status', return_value=[self.row]), \
                mock.patch.object(instance, 'forward',
                                  side_effect=lambda argv: sent.append(argv) or forwarded), \
                mock.patch.object(A.subprocess, 'Popen',
                                  side_effect=lambda cmd, **k: spawned.append(cmd) or
                                  mock.Mock(pid=1, poll=lambda: None)), \
                mock.patch.object(A, '_desktop'), mock.patch.object(A, '_say'), \
                patch_cli('load_config', return_value={'unattended': True}), \
                patch_cli('offer_base_on_install', return_value=self.new_games):
            delay = self.agent.task_torrents()
            self.agent.task_torrents()                           # never twice
        return delay, spawned, sent

    def _free_items(self, *ids):
        return [Alerts.free(i, f'Game {i}') for i in ids]

    def test_task_free_runs_without_gamedb(self):
        from nexus import freebies, gamedb
        alerts.STATE.unlink(missing_ok=True)
        self.addCleanup(alerts.STATE.unlink, missing_ok=True)
        sent, items = [], self._free_items(1)
        res = lambda: {'items': items, 'fetched_at': 1.0, 'stale': False, 'error': None}  # noqa: E731
        s = {'free': True, 'atl': True, 'sale': False, 'sale_min_cut': 0, 'fitgirl': True,
             'repack_updates': True, 'proton': True}
        with mock.patch.object(gamedb, 'configured', return_value=False), \
                mock.patch.object(freebies, 'load', side_effect=lambda **k: res()), \
                mock.patch.object(freebies, 'services', return_value=['epic']), \
                mock.patch.object(alerts, 'settings', return_value=s), \
                mock.patch.object(instance, 'window_running', return_value=True), \
                mock.patch.object(A, 'send_alerts', side_effect=lambda n, **k: sent.append(n)), \
                mock.patch.object(A, '_say'):
            self.assertEqual(self.agent.task_free(), A.EVERY['free'])    # first look: recorded
            items.append(self._free_items(2)[0])
            self.agent.task_free()
        self.assertEqual([[i['key'] for i in n] for n in sent], [[], ['free:2']])
        self.assertEqual(A.EVERY['free'], 2700)

    def test_task_free_survives_an_outage_with_nothing_cached(self):
        from nexus import freebies
        down = {'items': [], 'fetched_at': None, 'stale': True, 'error': {'message': 'down'}}
        with mock.patch.object(freebies, 'load', return_value=down), \
                mock.patch.object(A, 'send_alerts') as send, mock.patch.object(A, '_say'):
            self.assertEqual(self.agent.task_free(), A.EVERY['free'])
        send.assert_not_called()

    def test_store_task_offline_says_nothing(self):
        import inspect
        from nexus import storeupdates
        from nexus.sources import gog
        entry = {'slug': 'sample-bento', 'store': 'gog', 'store_id': '1000002',
                 'store_build': '3333'}
        cache = storeupdates.cache_path()
        cache.unlink(missing_ok=True)
        self.addCleanup(cache.unlink, missing_ok=True)
        with mock.patch.object(storeupdates, '_ask',
                               side_effect=gog.GogError("couldn't reach GOG", 'network')) as ask, \
                patch_cli('load_registry', return_value={'games': {'sample-bento': entry}}), \
                mock.patch.object(A, '_say') as say, \
                mock.patch('sys.stdout', io.StringIO()) as out, \
                mock.patch('sys.stderr', io.StringIO()) as err:
            self.assertEqual(self.agent.task_store(), A.EVERY['store'])
        self.assertEqual(ask.call_count, 1)
        say.assert_not_called()
        self.assertEqual((out.getvalue(), err.getvalue()), ('', ''))
        self.assertFalse(cache.exists())
        self.assertEqual(A.EVERY['store'], 6 * 3600)
        self.assertIn("'store'", inspect.getsource(A.Agent.run))        # staggered like the rest

    def test_check_alerts_asks_the_store_unless_dry_run(self):
        from nexus import gamedb, repackfeed, storeupdates
        with mock.patch.object(gamedb, 'configured', return_value=False), \
                mock.patch.object(alerts, 'settings', return_value={'free': False}), \
                mock.patch.object(repackfeed, 'updates', return_value={}), \
                mock.patch.object(storeupdates, 'check') as check, \
                patch_cli('load_registry', return_value={'games': {}}), \
                patch_cli('ge_update', return_value=(None, False)), \
                patch_cli('send_alerts'), \
                mock.patch('sys.stdout', io.StringIO()):
            cli.cmd_check_alerts(True, True)
            check.assert_not_called()
            cli.cmd_check_alerts(True, False)
            check.assert_called_once()

    def test_check_alerts_and_the_agent_tell_a_steam_sale(self):
        """w-292: no Game-db, a Steam account, the sale alert on."""
        from nexus import gamedb, localdeals, repackfeed
        alerts.STATE.unlink(missing_ok=True)
        self.addCleanup(alerts.STATE.unlink, missing_ok=True)
        s = {'free': False, 'atl': True, 'sale': True, 'sale_min_cut': 50, 'fitgirl': True,
             'repack_updates': True, 'proton': True}
        games = [wish(1, 'One', onSale=True, cutPct=60)]
        answer = lambda **k: {'data': {'wishlist': list(games)}, 'fetched_at': 1.0,   # noqa: E731
                              'error': None, 'partial': None}
        sent = []
        with mock.patch.object(gamedb, 'configured', return_value=False), \
                mock.patch.object(gamedb, 'sync_games') as sync, \
                mock.patch.object(localdeals, 'available', return_value=True), \
                mock.patch.object(localdeals, 'itad_key', return_value=None), \
                mock.patch.object(localdeals, 'summary', side_effect=answer), \
                mock.patch.object(alerts, 'settings', return_value=s), \
                mock.patch.object(repackfeed, 'updates', return_value={}), \
                patch_cli('load_registry', return_value={'games': {}}), \
                patch_cli('ge_update', return_value=(None, False)), \
                patch_cli('send_alerts', side_effect=lambda new, **k: sent.append(
                    [i['title'] for i in new])), \
                mock.patch('sys.stdout', io.StringIO()):
            self.assertEqual(self.agent.task_deals(), A.EVERY['deals'])
            games.append(wish(2, 'Two', onSale=True, cutPct=75))
            self.agent.task_deals()
            games.append(wish(3, 'Three', onSale=True, cutPct=80))
            cli.cmd_check_alerts(True, False)
            cli.cmd_check_alerts(True, False)
            sync.assert_not_called()
        self.assertEqual(sent, [[], ['Two'], ['Three'], []])

    def test_check_alerts_includes_free_without_gamedb(self):
        from nexus import freebies, gamedb, repackfeed
        alerts.STATE.unlink(missing_ok=True)
        self.addCleanup(alerts.STATE.unlink, missing_ok=True)
        s = {'free': True, 'atl': True, 'sale': False, 'sale_min_cut': 0, 'fitgirl': True,
             'repack_updates': True, 'proton': True}
        asked = []
        load = lambda **k: asked.append(k) or {'items': self._free_items(7), 'fetched_at': 1.0,   # noqa: E731
                                             'stale': False, 'error': None}
        with mock.patch.object(gamedb, 'configured', return_value=False), \
                mock.patch.object(freebies, 'load', side_effect=load), \
                mock.patch.object(freebies, 'services', return_value=['epic']), \
                mock.patch.object(alerts, 'settings', return_value=s), \
                mock.patch.object(repackfeed, 'updates', return_value={}), \
                patch_cli('load_registry', return_value={'games': {}}), \
                patch_cli('ge_update', return_value=(None, False)), \
                patch_cli('send_alerts'), \
                mock.patch('sys.stdout', io.StringIO()) as out:
            cli.cmd_check_alerts(True, True)                    # --dry-run: cache only
            self.assertEqual(asked, [{'cache_only': True}])
            dry = json.loads(out.getvalue())
            self.assertEqual([i['key'] for i in dry['alerts']], ['free:7'])
            out.truncate(0)
            out.seek(0)
            cli.cmd_check_alerts(True, False)                   # primes
            self.assertEqual(json.loads(out.getvalue())['alerts'], [])
            self.assertEqual(asked[-1], {'cache_only': False})

    def test_check_alerts_free_off_does_not_prime_it(self):
        from nexus import freebies, gamedb, repackfeed
        alerts.STATE.unlink(missing_ok=True)
        self.addCleanup(alerts.STATE.unlink, missing_ok=True)
        base = {'atl': True, 'sale': False, 'sale_min_cut': 0, 'fitgirl': True,
                'repack_updates': True, 'proton': True}
        items = [self._free_items(1)[0]]
        load = lambda **k: {'items': items, 'fetched_at': 1.0, 'stale': False,   # noqa: E731
                            'error': None}

        def check(free_on):
            with mock.patch.object(gamedb, 'configured', return_value=False), \
                    mock.patch.object(freebies, 'load', side_effect=load), \
                    mock.patch.object(freebies, 'services', return_value=['epic']), \
                    mock.patch.object(alerts, 'settings',
                                      return_value={**base, 'free': free_on}), \
                    mock.patch.object(repackfeed, 'updates', return_value={}), \
                    patch_cli('load_registry', return_value={'games': {}}), \
                    patch_cli('ge_update', return_value=(None, False)), \
                    patch_cli('send_alerts'), \
                    mock.patch('sys.stdout', io.StringIO()) as out:
                cli.cmd_check_alerts(True, False)
            return [i['key'] for i in json.loads(out.getvalue())['alerts']]
        self.assertEqual(check(False), [])
        self.assertNotIn('free', alerts._load()['primed'])       # switched off: not primed
        self.assertEqual(check(True), [])                        # first on-check only records
        items.append(self._free_items(2)[0])
        self.assertEqual(check(True), ['free:2'])

    def test_slowplay_runs_only_without_a_window(self):
        from nexus import slowplay
        calls = []
        with mock.patch.object(slowplay, 'sync',
                               side_effect=lambda playing, **k: calls.append(playing) or 'idle'), \
                mock.patch.object(slowplay, 'option', return_value=True), \
                mock.patch.object(slowplay, 'pending', return_value=False), \
                mock.patch.object(A, 'playing', return_value=True), \
                mock.patch.object(A, '_say'):
            with mock.patch.object(instance, 'window_running', return_value=True):
                self.assertEqual(self.agent.task_slowplay(), 15)
            self.assertEqual(calls, [])                     # the window does it
            with mock.patch.object(instance, 'window_running', return_value=False):
                self.assertEqual(self.agent.task_slowplay(), 15)
            self.assertEqual(calls, [True])
            with mock.patch.object(instance, 'window_running', return_value=False), \
                    mock.patch.object(slowplay, 'option', return_value=False):
                self.agent.task_slowplay()                  # off and nothing pending: no look
            self.assertEqual(calls, [True])

    def test_exe_only_game_counts_as_playing_and_keeps_the_slowdown(self):
        from nexus import slowplay, steamlib
        r = {'appids': [], 'slugs': [], 'exes': ['game.exe'], 'paths': []}
        reg = {'games': {'g': {'slug': 'g', 'exe': 'C:\\G\\Game.exe'}}}
        with mock.patch.object(steamlib, 'running', return_value=r), \
                mock.patch.object(A, 'load_registry', return_value=reg), \
                mock.patch.object(steamlib, 'heroic_store_games', return_value=[]), \
                mock.patch.object(steamlib, 'find_heroic_config', return_value=None), \
                mock.patch('nexus.sources.installed_games', return_value=[]):
            self.assertTrue(A.playing())
            other = dict(r, exes=['other.exe'])
            with mock.patch.object(steamlib, 'running', return_value=other):
                self.assertFalse(A.playing())
            calls = []
            with mock.patch.object(slowplay, 'sync',
                                   side_effect=lambda p, **k: calls.append(p) or 'kept'):
                from nexus.cli import entry
                args = entry.build_parser().parse_args(['--torrent-while-playing', 'sync'])
                with mock.patch('sys.stdout', io.StringIO()):
                    cli.cmd_torrent(args, Path('/nowhere'))
            self.assertEqual(calls, [True])

    def test_hands_the_install_to_an_open_window(self):
        delay, spawned, sent = self._torrents(forwarded=True)
        self.assertEqual(sent, [['--agent-install', str(self.folder), 'c' * 40]])
        self.assertEqual(spawned, [])
        self.assertEqual(delay, 60)
        self.assertIn(str(self.folder), self.agent.skip)       # not offered as a download too

    def test_installs_by_itself_with_no_window(self):
        _d, spawned, sent = self._torrents(forwarded=False)
        self.assertEqual(len(spawned), 1)
        cmd = spawned[0]
        cli = NX.cli_command()
        self.assertEqual(cmd[:len(cli)], cli)
        # New games follow the base launch profile (w-181) where there is one.
        base = ['--use-base-profile'] if features.has('launch_profiles') else []
        self.assertEqual(cmd[len(cli):], [str(self.folder), '--yes', '--log', '--defer-steam',
                                   *base, '--from-torrent', 'c' * 40])
        self.assertEqual([n for _p, n in self.agent.children], ['Game'])
        with patch_cli('offer_base_on_install', return_value=False):
            self.assertNotIn('--use-base-profile', A.install_cmd('/x', 'c' * 40, {}))

    def test_a_task_that_raises_doesnt_stop_the_loop(self):
        ag = A.Agent(Path(self.tmp.name))
        calls = []

        def boom():
            calls.append(1)
            ag.stop = True
            raise RuntimeError("nope")
        ag.task_torrents = boom
        for t in ('scan', 'feed', 'index', 'deals', 'proton', 'art', 'facts', 'stats'):
            setattr(ag, 'task_' + t, lambda: 60)
        with mock.patch.object(A, 'TICK', 0), mock.patch.object(A.time, 'monotonic',
                                                               side_effect=iter(range(0, 10**6, 100)).__next__), \
                mock.patch.object(A, '_say'):
            ag.run()
        self.assertEqual(calls, [1])

    def test_stats_task_pings_hourly(self):
        from nexus import stats
        ag = A.Agent(Path(self.tmp.name))
        seen = []
        with mock.patch.object(A, 'load_config', lambda: {'stats_count': True}), \
                mock.patch.object(stats, 'ping', lambda cfg: seen.append(cfg) or
                                  {'sent': True, 'ok': False, 'error': 'offline'}), \
                mock.patch.object(A, '_say') as say:
            self.assertEqual(ag.task_stats(), A.EVERY['stats'])
        self.assertEqual(seen, [{'stats_count': True}])
        self.assertIn('offline', say.call_args[0][0])
        self.assertEqual(A.EVERY['stats'], 3600)

    def _facts(self, out=b'{}', wait=0.0, play=False):
        from nexus import facts
        runs = []
        with mock.patch.object(A, 'playing', return_value=play), \
                mock.patch.object(facts, 'wait_seconds', return_value=wait), \
                mock.patch.object(A.subprocess, 'run', side_effect=lambda cmd, **k:
                                  runs.append(cmd) or mock.Mock(stdout=out)):
            return self.agent.task_facts(), runs

    def test_facts_runs_a_batch_in_its_own_process(self):
        delay, runs = self._facts(json.dumps({'fill': {'left': 7}}).encode())
        cli = NX.cli_command()
        self.assertEqual(runs, [[*cli, '--game-facts', '--fill', str(A.FACTS_BATCH), '--json']])
        self.assertEqual(delay, A.EVERY['facts'])
        self.assertLessEqual(A.FACTS_BATCH * 3600 / A.EVERY['facts'], 40)    # the hourly budget

    def test_facts_waits_while_playing_or_rate_limited(self):
        self.assertEqual(self._facts(play=True), (600, []))
        self.assertEqual(self._facts(wait=1800.0), (1800.0, []))
        self.assertEqual(self._facts(wait=5.0), (60, []))

    def test_facts_idles_when_nothing_is_missing(self):
        self.assertEqual(self._facts(json.dumps({'fill': {'left': 0}}).encode())[0],
                         A.EVERY['facts_idle'])
        self.assertEqual(self._facts(b'not json')[0], A.EVERY['facts'])

    def test_scan_announces_through_the_window_or_the_desktop(self):
        watch.STATE.unlink(missing_ok=True)
        self.addCleanup(watch.STATE.unlink, missing_ok=True)
        with watch.edit_seen() as box:
            box['seen'] = []
        cand = {'path': str(self.folder), 'name': 'Game', 'fingerprint': 'f', 'size_bytes': 9,
                'complete': True, 'installed': False, 'update_for': None}
        desk = []
        with patch_cli('resolve_scan_dirs', return_value=[Path(self.tmp.name)]), \
                patch_cli('scan_repacks', return_value=[cand]), \
                mock.patch.object(instance, 'forward', return_value=False), \
                mock.patch.object(A, '_desktop', side_effect=lambda t, b: desk.append(t)):
            self.assertEqual(self.agent.task_scan(), A.EVERY['scan_waiting'])   # size new
            self.agent.scan_waiting = True
            self.agent.task_scan()
            self.agent.task_scan()
        self.assertEqual(desk, ["Game is ready to install"])


class Service(unittest.TestCase):
    """The systemd side, on any OS (FEATURES as on Linux)."""

    def setUp(self):
        p = mock.patch.object(features, 'FEATURES', features.ALL)
        p.start()
        self.addCleanup(p.stop)

    def test_enable_writes_the_unit_then_asks_systemd(self):
        unit = A.UNIT_DIR / A.UNIT_NAME
        self.addCleanup(unit.unlink, missing_ok=True)
        calls = []

        def systemctl(*args):
            calls.append(args)
            return mock.Mock(returncode=0, stdout='enabled\n' if 'is-enabled' in args else
                             'active\n', stderr='')
        with mock.patch.object(A, '_systemctl', side_effect=systemctl), \
                mock.patch('sys.stdout'):
            self.assertEqual(A.cmd_agent_enable(True, True), 0)
        text = unit.read_text()
        self.assertIn(f'ExecStart="{cli.CLI_BIN}" --agent', text)
        self.assertIn('WantedBy=default.target', text)
        self.assertEqual(calls[:2], [('daemon-reload',), ('enable', '--now', A.UNIT_NAME)])

    def test_enable_reports_a_failing_systemctl(self):
        self.addCleanup((A.UNIT_DIR / A.UNIT_NAME).unlink, missing_ok=True)
        out = []
        with mock.patch.object(A, '_systemctl', return_value=None), \
                mock.patch('builtins.print', side_effect=lambda *a, **k: out.append(a[0])):
            self.assertEqual(A.cmd_agent_enable(True, True), 1)
        self.assertIn('systemctl not found', json.loads(out[-1])['errors'][0])

    def test_the_desktop_line_goes_through_the_platform(self):
        with mock.patch.object(platform, 'notify_local') as note:
            A._desktop("T", "B")
        note.assert_called_once_with("T", "B")
        with mock.patch.object(platform, 'notify_local', side_effect=OSError("x")), \
                mock.patch.object(A, '_say') as say:
            A._desktop("T", "B")                        # reported, never raised
        self.assertIn("desktop notification", say.call_args[0][0])


class StartWithWindows(unittest.TestCase):
    """No systemd on Windows: --agent-enable puts a shortcut to
    `nexus --hidden` in the Startup folder instead. Checked on Linux with
    FEATURES as on Windows and the platform calls stood in for."""

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.startup = Path(self.dir.name) / 'Startup'
        self.made = []

        def lnk(path, target, args='', workdir=None, icon=None):
            self.made.append((Path(path), Path(target), args, workdir, icon))
            Path(path).parent.mkdir(parents=True, exist_ok=True)
            Path(path).write_bytes(b'L')
        for p in (mock.patch.object(features, 'FEATURES', frozenset()),
                  mock.patch.object(platform, 'startup_dir', return_value=self.startup),
                  mock.patch.object(platform, 'gui_command', return_value=[
                      r'C:\Py\pythonw.exe', r'C:\src\nexus\gui\__main__.py']),
                  mock.patch.object(platform, 'create_shortcut', side_effect=lnk),
                  mock.patch.object(instance, 'window_running', return_value=False),
                  mock.patch.object(A, '_systemctl', side_effect=AssertionError("systemd"))):
            p.start()
            self.addCleanup(p.stop)

    def enable(self, on: bool) -> tuple[int, dict]:
        out = []
        with mock.patch('builtins.print', side_effect=lambda *a, **k: out.append(a[0])):
            rc = A.cmd_agent_enable(on, True)
        return rc, json.loads(out[-1])

    def test_on_writes_the_shortcut_and_off_removes_it(self):
        rc, s = self.enable(True)
        self.assertEqual((rc, s['errors']), (0, []))
        link, target, args, _wd, _icon = self.made[0]
        self.assertEqual(link, self.startup / 'Nexus.lnk')
        self.assertEqual(target, Path(r'C:\Py\pythonw.exe'))
        self.assertTrue(args.endswith('--hidden'), args)
        self.assertIn('__main__.py', args)
        self.assertTrue(s['startup'] and s['enabled'])
        self.assertFalse(s['systemd'])
        self.assertTrue(A.agent_status()['enabled'])
        rc, s = self.enable(False)
        self.assertEqual(rc, 0)
        self.assertFalse(link.exists())
        self.assertFalse(s['enabled'])
        rc, s = self.enable(False)                      # already off: still fine
        self.assertEqual((rc, s['errors']), (0, []))

    def test_a_shortcut_that_fails_is_reported(self):
        with mock.patch.object(platform, 'create_shortcut', side_effect=OSError("denied")):
            rc, s = self.enable(True)
        self.assertEqual(rc, 1)
        self.assertIn("denied", s['errors'][0])
        self.assertFalse(s['enabled'])

    def test_status_text(self):
        out = []
        with mock.patch('builtins.print', side_effect=lambda *a, **k: out.append(a[0])):
            A.cmd_agent_status(False)
        self.assertEqual(out[0], "Start with Windows: off")


if __name__ == '__main__':
    unittest.main()
