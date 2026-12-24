"""w-261: play time goes back to Epic and GOG after a session, when the
store's switch is on (off by default). Sessions wait in a private queue and
are sent by `flush`; a network failure, 401, 429 or 5xx keeps them for next
time, any other refusal drops them. Endpoints as Heroic uses them."""

import json
import os
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
import tests.sandbox  # noqa: E402,F401  (HOME -> a temp dir; before any nexus import)
from nexus import net, storeplaytime as SP  # noqa: E402

START = datetime(2026, 12, 22, 20, 0, 0)
EPIC = {'slug': 'hades', 'store': 'epic', 'store_id': 'Min', 'display_name': 'Hades'}
GOG = {'slug': 'witcher', 'store': 'gog', 'store_id': '1207664643', 'display_name': 'Witcher'}
TOKENS = {'epic': {'account_id': 'acc123'}, 'gog': {'user_id': '4711'}}


class Base(unittest.TestCase):
    def setUp(self):
        SP.queue_path().unlink(missing_ok=True)
        self.sent, self.reply = [], {}
        self.on = {'epic': True, 'gog': True}
        for p in (mock.patch.object(SP, '_enabled', lambda store: self.on[store]),
                  mock.patch.object(SP, '_access', lambda store: f'tok-{store}'),
                  mock.patch.object(SP, '_who', lambda store: TOKENS[store][
                      'account_id' if store == 'epic' else 'user_id'])):
            p.start()
            self.addCleanup(p.stop)

    def post(self, url, data, headers, method):
        self.sent.append((method, url, json.loads(data), headers))
        r = self.reply.get(url.split('/')[2])
        if isinstance(r, Exception):
            raise r
        return b'{}'

    def queued(self):
        return SP._load()['sessions']


class Sending(Base):
    def test_epic_gets_a_put_with_iso_times_and_a_steady_machine_id(self):
        SP.record(EPIC, START, START + timedelta(minutes=42))
        SP.flush(post=self.post)
        (method, url, body, headers), = self.sent
        self.assertEqual(method, 'PUT')
        self.assertEqual(url, 'https://library-service.live.use1a.on.epicgames.com'
                              '/library/api/public/playtime/account/acc123')
        self.assertEqual(body['artifactId'], 'Min')
        self.assertTrue(body['startTime'].endswith('Z') and body['endTime'].endswith('Z'))
        start = datetime.fromisoformat(body['startTime'].replace('Z', '+00:00'))
        end = datetime.fromisoformat(body['endTime'].replace('Z', '+00:00'))
        self.assertEqual(end - start, timedelta(minutes=42))
        self.assertEqual((body['startSegment'], body['endSegment']), (True, True))
        self.assertEqual(headers['Authorization'], 'Bearer tok-epic')
        machine = body['machineId']
        SP.record(EPIC, START, START + timedelta(minutes=5))
        SP.flush(post=self.post)
        self.assertEqual(self.sent[-1][2]['machineId'], machine)
        self.assertEqual(self.queued(), [])

    def test_gog_gets_a_post_with_unix_start_and_whole_minutes(self):
        SP.record(GOG, START, START + timedelta(minutes=90, seconds=50))
        SP.flush(post=self.post)
        (method, url, body, headers), = self.sent
        self.assertEqual((method, url), ('POST', 'https://gameplay.gog.com/games/1207664643'
                                                 '/users/4711/sessions'))
        self.assertEqual(body, {'session_date': int(START.astimezone(timezone.utc).timestamp()),
                                'time': 90})
        self.assertEqual(headers['Authorization'], 'Bearer tok-gog')

    def test_nothing_for_other_games_short_runs_or_a_switch_off(self):
        SP.record({'slug': 'r', 'source': 'install'}, START, START + timedelta(hours=1))
        SP.record({**EPIC, 'store_id': ''}, START, START + timedelta(hours=1))
        SP.record(EPIC, START, START + timedelta(seconds=59))
        self.on['gog'] = False
        SP.record(GOG, START, START + timedelta(hours=1))
        self.assertEqual(self.queued(), [])
        SP.flush(post=self.post)
        self.assertEqual(self.sent, [])


class Overlap(Base):
    def test_a_session_recorded_while_sending_stays_queued(self):
        SP.record(EPIC, START, START + timedelta(minutes=10))

        def post(*a):
            SP.record(GOG, START, START + timedelta(minutes=20))
            return self.post(*a)
        self.assertEqual(SP.flush(post=post), {'sent': 1, 'kept': 0, 'dropped': 0})
        self.assertEqual([s['store'] for s in self.queued()], ['gog'])
        SP.flush(post=self.post)
        self.assertEqual([m for m, *_ in self.sent], ['PUT', 'POST'])

    def test_a_killed_flush_does_not_send_a_session_twice(self):
        SP.record(EPIC, START, START + timedelta(minutes=10))
        SP.record(EPIC, START, START + timedelta(minutes=20))

        def post(*a):
            if self.sent:
                raise KeyboardInterrupt
            return self.post(*a)
        with self.assertRaises(KeyboardInterrupt):
            SP.flush(post=post)
        self.assertEqual(len(self.queued()), 1)


class Failures(Base):
    def test_offline_401_429_and_5xx_wait_other_refusals_are_dropped(self):
        for status, kept in ((None, True), (401, True), (429, True), (503, True),
                             (400, False), (404, False)):
            with self.subTest(status=status):
                SP.queue_path().unlink(missing_ok=True)
                self.reply = {'gameplay.gog.com': net.NetError('no', status)}
                SP.record(GOG, START, START + timedelta(minutes=10))
                SP.flush(post=self.post)
                self.assertEqual(len(self.queued()), 1 if kept else 0)
        self.reply = {}
        SP.flush(post=self.post)                      # back online: the kept one goes
        self.assertEqual(self.queued(), [])

    def test_signed_out_keeps_the_session_and_old_ones_expire(self):
        def signed_out(store):
            raise SP.NotSignedIn(store)
        SP.record(EPIC, START, START + timedelta(minutes=10))
        with mock.patch.object(SP, '_access', signed_out):
            SP.flush(post=self.post)
        self.assertEqual(len(self.queued()), 1)
        SP.flush(post=self.post, now=START + timedelta(days=SP.KEEP_DAYS + 1))
        self.assertEqual((self.sent, self.queued()), ([], []))       # too old: dropped, unsent

    def test_a_store_switched_off_later_sends_nothing_and_drops_its_queue(self):
        SP.record(EPIC, START, START + timedelta(minutes=10))
        self.on['epic'] = False
        SP.flush(post=self.post)
        self.assertEqual((self.sent, self.queued()), ([], []))

    @unittest.skipUnless(os.name == 'posix', "POSIX file modes")
    def test_the_queue_is_private(self):
        SP.record(EPIC, START, START + timedelta(minutes=10))
        self.assertEqual(os.stat(SP.queue_path()).st_mode & 0o777, 0o600)


class AfterSession(Base):
    def test_the_tracker_queues_then_sends_from_a_detached_job(self):
        from nexus.cli import sunshine
        spawned = []
        with mock.patch('nexus.platform.spawn_detached', lambda cmd, **kw: spawned.append(cmd)):
            sunshine.send_store_playtime(EPIC, START, START + timedelta(minutes=20))
            sunshine.send_store_playtime({'slug': 'r'}, START, START + timedelta(minutes=20))
        self.assertEqual([c[-1] for c in spawned], ['--send-store-playtime'])
        self.assertEqual(len(self.queued()), 1)


class Setting(unittest.TestCase):
    def test_off_unless_switched_on(self):
        from nexus.cli import config
        cfg = config.load_config()
        self.assertIs(cfg['send_playtime_epic'], False)
        self.assertIs(cfg['send_playtime_gog'], False)


if __name__ == '__main__':
    unittest.main()
