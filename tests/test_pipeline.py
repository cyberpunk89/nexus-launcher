"""nexus/pipeline.py: one card per tracked download, from the torrent client
through the install to Ready (Download, Verify, Install, Finish), the disk
forecast and the Grab sheet's space check. Pure: fake rows and times only."""

import json
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
import tests.sandbox  # noqa: E402,F401  (HOME -> a temp dir; before any nexus import)
from nexus import pipeline as P  # noqa: E402

NOW = 1_800_000_000.0
H = 'a' * 40
GB = 1 << 30


def iso(epoch):
    return datetime.fromtimestamp(epoch).isoformat(timespec='seconds')


def row(**kw):
    """A tracked torrent as `--torrents --all` lists it."""
    r = {'hash': H, 'name': 'Test Game [x]', 'title': 'Test Game', 'slug': 'test-game',
         'appid': '7', 'tracked': True, 'auto_install': True, 'installed': False,
         'percent': 40.0, 'done': False, 'state': 'downloading', 'rate': 5 << 20, 'eta': 600,
         'size': 10 * GB, 'dir': '/dl', 'path': '/dl/Test Game [x]', 'error': None,
         'repack_bytes': 10 * GB, 'original_bytes': 30 * GB}
    r.update(kw)
    return r


def prog(**kw):
    """A progress file (DATA_DIR/pipeline/<hash>.json)."""
    p = {'v': 1, 'hash': H, 'slug': 'test-game', 'stage': 'install', 'step': 'Installing',
         'written': 12 * GB, 'expected': 30 * GB, 'rate': 100 << 20, 'done': None,
         'total': None, 'update': False, 'dest': '/games/test-game',
         'started_at': NOW - 300, 'updated_at': NOW - 2, 'pid': 4242}
    p.update(kw)
    return p


def card(r, p=None, alive=(4242,), **kw):
    got = P.cards([r], {H: p} if p else {}, NOW, set(alive), **kw)
    return got[0] if got else None


def track(c):
    return {t['stage']: t['status'] for t in c['track']}


class Stages(unittest.TestCase):
    def test_every_download_state(self):
        cases = [({'gone': True}, 'gone'), ({'error': 'tracker down'}, 'error'),
                 ({'done': True, 'percent': 100.0}, 'done'), ({'state': 'paused'}, 'paused'),
                 ({'state': None, 'paused': True}, 'paused'), ({'state': 'queued'}, 'queued'),
                 ({'state': 'checking'}, 'checking'), ({'state': 'downloading'}, 'downloading'),
                 ({'state': 'unknown'}, 'downloading')]
        for extra, want in cases:
            self.assertEqual(P.download_state(row(**extra)), want, extra)
        for state in ('queued', 'checking', 'downloading', 'paused'):
            c = card(row(state=state))
            self.assertEqual((c['stage'], c['state']), ('download', state))
            self.assertEqual(c['key'], f'torrent:{H}')
            self.assertEqual(c['download'], {'done': 4 * GB, 'total': 10 * GB,
                                             'rate': 5 << 20, 'eta': 600})
            self.assertIsNone(c['install'])
        c = card(row(error='tracker down'))
        self.assertEqual((c['stage'], c['state'], c['error']), ('download', 'error', 'tracker down'))
        self.assertEqual(track(c)['download'], 'failed')
        c = card(row())
        self.assertEqual((c['eta'], c['eta_est']), (600, False))
        self.assertEqual(c['need'], {'download': 6 * GB, 'install': 30 * GB})
        # A finished download nobody started installing: "downloaded", and
        # its install space isn't counted (it may never be installed).
        c = card(row(done=True, percent=100.0, state='seeding', auto_install=False))
        self.assertEqual((c['stage'], c['state'], c['step']), ('install', 'downloaded',
                                                               "Downloaded"))
        self.assertEqual((track(c)['download'], track(c)['install']), ('done', 'todo'))
        self.assertEqual(c['need'], {'download': 0, 'install': 0})
        self.assertIsNone(c['reason'])
        # Untracked and gone ones get no card.
        self.assertIsNone(card(row(tracked=False)))
        self.assertIsNone(card(row(gone=True)))

    def test_progress_file_fresh_stale_dead_pid(self):
        p = prog()
        self.assertTrue(P.fresh(p, NOW, {4242}))
        self.assertFalse(P.fresh(p, NOW, {1}))                      # its CLI is gone
        self.assertFalse(P.fresh(prog(updated_at=NOW - 61), NOW, {4242}))
        self.assertFalse(P.fresh({'junk': 1}, NOW, {4242}))
        r = row(done=True, percent=100.0, install_started=iso(NOW - 300))
        c = card(r, p)
        self.assertEqual((c['stage'], c['state'], c['step']), ('install', 'installing',
                                                               'Installing'))
        self.assertEqual(c['install'], {'written': 12 * GB, 'expected': 30 * GB,
                                        'rate': 100 << 20, 'update': False})
        self.assertAlmostEqual(c['track'][2]['frac'], 0.4)
        self.assertEqual((c['eta'], c['eta_est']), ((18 * GB) // (100 << 20), True))
        self.assertEqual(c['need']['install'], 18 * GB)
        self.assertEqual(c['need']['download'], 0)
        # A file left behind (killed: no heartbeat, or its process is gone):
        # the install stopped.
        for stale in (prog(updated_at=NOW - 120), prog(pid=99)):
            c = card(r, stale)
            self.assertEqual((c['state'], c['reason']), ('failed', 'stopped'))
            self.assertIsNone(c['install'])
        c = card(r, prog(stage='finish', step='Adding it to your library'))
        self.assertEqual((c['stage'], c['state']), ('finish', 'finishing'))
        self.assertEqual(track(c)['install'], 'done')

    def test_installed_is_ready_24h(self):
        r = row(done=True, percent=100.0, installed=True, install_started=iso(NOW - 4000),
                installed_at=iso(NOW - 3600))
        c = card(r)
        self.assertEqual((c['stage'], c['state'], c['overall']), ('ready', 'ready', 1.0))
        self.assertEqual(c['installed_at'], iso(NOW - 3600))
        self.assertEqual(set(track(c).values()) - {'skipped'}, {'done'})
        self.assertEqual(c['need'], {'download': 0, 'install': 0})
        self.assertIsNone(c['eta'])
        self.assertIsNone(card(row(installed=True, installed_at=iso(NOW - 25 * 3600))))
        self.assertIsNone(card(row(installed=True)))         # before installed_at existed
        # "installed" wins over a progress file the CLI left behind.
        self.assertEqual(card(r, prog())['state'], 'ready')
        # Gone from the client after the install: still Ready for the day.
        self.assertEqual(card({**r, 'gone': True})['state'], 'ready')

    def test_waiting_and_failed(self):
        r = row(done=True, percent=100.0, install_started=iso(NOW - 100))
        c = card(r)
        self.assertEqual((c['stage'], c['state']), ('install', 'waiting'))
        self.assertEqual(track(c)['install'], 'active')
        c = card({**r, 'install_failed': iso(NOW - 50)})
        self.assertEqual((c['stage'], c['state'], c['reason']), ('install', 'failed', 'error'))
        self.assertEqual(track(c)['install'], 'failed')
        self.assertIsNone(c['eta'])
        for why, step in (('uac', "The admin prompt was declined"),
                          ('cancelled', "Install cancelled")):
            c = card({**r, 'install_failed': iso(NOW - 50), 'install_failed_reason': why})
            self.assertEqual((c['state'], c['reason'], c['step']), ('failed', why, step))
        # Started a day ago and never wrote a word (killed at once): stopped.
        c = card({**r, 'install_started': iso(NOW - 2 * 86400)})
        self.assertEqual((c['state'], c['reason']), ('failed', 'stopped'))
        # A queued install (claimed, no file yet) is still just waiting.
        self.assertEqual(card({**r, 'install_started': iso(NOW - 3600)})['state'], 'waiting')
        # Started again after the failure: waiting, not failed.
        c = card({**r, 'install_failed': iso(NOW - 200)})
        self.assertEqual(c['state'], 'waiting')
        # A live install beats an older failure mark.
        c = card({**r, 'install_failed': iso(NOW - 200)}, prog())
        self.assertEqual(c['state'], 'installing')

    def test_disk_failure_says_not_enough_space(self):
        r = row(done=True, percent=100.0, install_started=iso(NOW - 100),
                install_failed=iso(NOW - 50), install_failed_reason='disk')
        c = card(r)
        self.assertEqual((c['state'], c['reason'], c['step']),
                         ('failed', 'disk', "Not enough space to install"))

    def test_update_has_no_percent(self):
        r = row(done=True, percent=100.0, install_started=iso(NOW - 100))
        c = card(r, prog(update=True, expected=None))
        self.assertEqual((c['stage'], c['state']), ('install', 'updating'))
        self.assertIsNone(c['overall'])
        self.assertIsNone(c['track'][2]['frac'])
        self.assertIsNone(c['eta'])
        self.assertEqual(c['install']['update'], True)
        self.assertEqual(c['need']['install'], 0)
        # No Original Size known (a torrent added by hand): no install percent.
        c = card({**r, 'original_bytes': None}, prog(expected=None))
        self.assertEqual(c['state'], 'installing')
        self.assertIsNone(c['track'][2]['frac'])
        self.assertIsNone(c['eta'])

    def test_skipped_verify_folds_into_download(self):
        c = card(row())
        weights = {t['stage']: t['weight'] for t in c['track']}
        self.assertEqual([t['stage'] for t in c['track']], ['download', 'verify', 'install',
                                                            'finish'])
        self.assertAlmostEqual(weights['download'], 0.62)
        self.assertEqual(weights['verify'], 0)
        self.assertEqual(track(c)['verify'], 'skipped')
        self.assertAlmostEqual(c['overall'], 0.62 * 0.4)
        self.assertAlmostEqual(sum(weights.values()), 1.0)
        # Nexus's own MD5 check runs: Verify has its share and its bytes.
        r = row(done=True, percent=100.0, install_started=iso(NOW - 100))
        c = card(r, prog(stage='verify', step='Checking files', done=5 * GB, total=10 * GB,
                         written=None, expected=None, rate=None))
        self.assertEqual((c['stage'], c['state']), ('verify', 'verifying'))
        weights = {t['stage']: t['weight'] for t in c['track']}
        self.assertEqual((weights['download'], weights['verify']), (0.52, 0.10))
        self.assertAlmostEqual(c['overall'], 0.52 + 0.05)
        # ... and stays "done" once the install runs (total kept in the file).
        c = card(r, prog(done=10 * GB, total=10 * GB))
        self.assertEqual(track(c)['verify'], 'done')
        self.assertAlmostEqual(c['overall'], 0.62 + 0.33 * 0.4)

    def test_client_recheck_is_verify(self):
        # A finished download the client is re-checking is the Verify stage.
        c = card(row(state='checking', completed=True, done=True, percent=100.0, check=0.43))
        self.assertEqual((c['stage'], c['state']), ('verify', 'verifying'))
        self.assertEqual(track(c), {'download': 'done', 'verify': 'active',
                                    'install': 'todo', 'finish': 'todo'})
        self.assertEqual(c['track'][1]['frac'], 0.43)
        self.assertEqual(c['step'], "Checking files")
        self.assertIsNone(c['eta'])
        # No figure from the client (qBittorrent): indeterminate.
        c = card(row(state='checking', completed=True, done=True, percent=100.0, check=None))
        self.assertEqual(c['state'], 'verifying')
        self.assertIsNone(c['track'][1]['frac'])
        # Never finished: still a Download, with the figure.
        c = card(row(state='checking', completed=False, percent=60.0, check=0.43))
        self.assertEqual((c['stage'], c['state'], c['check']), ('download', 'checking', 0.43))
        # Gone / error / an install in progress keep their own states.
        self.assertIsNone(card(row(state='checking', completed=True, gone=True)))
        c = card(row(state='checking', completed=True, done=True, percent=100.0,
                     error='disk full'))
        self.assertEqual(c['state'], 'error')
        c = card(row(state='checking', completed=True, done=True), prog())
        self.assertEqual(c['state'], 'installing')

    def test_overall_capped_99(self):
        r = row(done=True, percent=100.0, install_started=iso(NOW - 100))
        c = card(r, prog(written=40 * GB))                       # more than the label said
        self.assertAlmostEqual(c['track'][2]['frac'], 0.99)
        c = card(r, prog(stage='finish', step='Adding it to your library'))
        self.assertLessEqual(c['overall'], 0.99)
        self.assertEqual(P.overall({'state': 'finishing', 'track': [
            {'stage': s, 'weight': w, 'frac': 1.0, 'status': 'done'} for s, w in P.STAGES]}),
            0.99)


def drive(id_, mount, free, roles):
    return {'id': id_, 'mount': mount, 'free': free, 'total': 1000 * GB, 'roles': roles}


def sample(drive='1', **kw):
    """One recorded install (pipeline-stats.json): 10 GB in 1000 s, 20 s to finish."""
    x = {'at': NOW - 86400, 'drive': drive, 'written': 10 * GB, 'expected': 10 * GB,
         'install_s': 1000.0, 'verify_bytes': None, 'verify_s': None, 'finish_s': 20.0}
    x.update(kw)
    return x


class Eta(unittest.TestCase):
    """One ETA across the stages that remain, once an install was recorded."""
    INSTALL = 30 * GB / (10 * GB / 1000)            # 3000 s: 30 GB at 10 GB per 1000 s

    def test_no_history_keeps_stage_eta(self):
        for stats in (None, [], [{'junk': 1}]):
            c = card(row(), stats=stats)
            self.assertEqual((c['eta'], c['eta_est'], c['eta_all']), (600, False, False))
        c = card(row())
        self.assertFalse(c['eta_all'])

    def test_one_install_covers_all_stages(self):
        s = [sample()]
        c = card(row(), stats=s)
        self.assertEqual(c['eta'], 600 + self.INSTALL + 20)
        self.assertTrue(c['eta_all'] and c['eta_est'])
        self.assertEqual(c['eta_stage'], 600)
        # Downloaded, waiting: the install and the finish.
        c = card(row(done=True, percent=100.0, state='seeding', eta=None), stats=s)
        self.assertEqual((c['state'], c['eta'], c['eta_all']), ('downloaded',
                                                                self.INSTALL + 20, True))
        c = card(row(done=True, percent=100.0, install_started=iso(NOW - 5)), stats=s)
        self.assertEqual((c['state'], c['eta']), ('waiting', self.INSTALL + 20))
        # Installing: what is left at the live rate, then the finish.
        c = card(row(done=True, percent=100.0, install_started=iso(NOW - 300)), prog(), stats=s)
        self.assertEqual(c['state'], 'installing')
        self.assertEqual(c['eta'], int(18 * GB / (100 << 20)) + 20)
        self.assertTrue(c['eta_all'])
        # Installing with no rate yet: the learned one.
        c = card(row(done=True, percent=100.0, install_started=iso(NOW - 300)),
                 prog(rate=None, written=10 * GB), stats=s)
        self.assertEqual(c['eta'], 20 * GB / (10 * GB / 1000) + 20)
        # Verifying: the rest of it at the learned check rate, install, finish.
        v = [sample(verify_bytes=10 * GB, verify_s=100.0)]
        c = card(row(done=True, percent=100.0, install_started=iso(NOW - 300)),
                 prog(stage='verify', step='Checking files', done=4 * GB, total=10 * GB,
                      written=None, expected=None, rate=None), stats=v)
        self.assertEqual(c['state'], 'verifying')
        self.assertEqual(c['eta'], 60 + self.INSTALL + 20)
        # ... and with no check history, the stage's own (none).
        c = card(row(done=True, percent=100.0, install_started=iso(NOW - 300)),
                 prog(stage='verify', step='Checking files', done=4 * GB, total=10 * GB,
                      written=None, expected=None, rate=None), stats=s)
        self.assertEqual((c['eta'], c['eta_all']), (None, False))

    def test_other_states_keep_the_stage_eta(self):
        s = [sample()]
        for kw in ({'state': 'paused'}, {'state': 'queued'},
                   {'state': 'checking', 'completed': True, 'done': True, 'percent': 100.0},
                   {'state': 'checking'}):
            c = card(row(**kw), stats=s)
            self.assertFalse(c['eta_all'], kw)
            self.assertIsNone(c['eta'], kw)
        c = card(row(done=True, percent=100.0, install_started=iso(NOW - 300)),
                 prog(update=True), stats=s)
        self.assertEqual(c['state'], 'updating')
        self.assertFalse(c['eta_all'])
        c = card(row(done=True, percent=100.0, install_started=iso(NOW - 300)),
                 prog(stage='finish', step='Finishing', written=1, expected=2), stats=s)
        self.assertFalse(c['eta_all'])

    def test_junk_stats_are_no_history(self):
        junk = [sample(written=0), sample(expected='big'), sample(install_s=0),
                sample(verify_bytes='x'), sample(verify_s=True), sample(written=True)]
        for j in junk:
            c = card(row(), stats=[j])
            self.assertEqual((c['eta'], c['eta_all']), (600, False), j)
        self.assertIsNone(P.learned([sample(written=0)], '1'))
        self.assertIsNone(P.eta({'state': 'downloading', 'original_bytes': GB, 'eta_stage': 5,
                                 'drives': {}}, [{'written': 0, 'install_s': 5}]))
        import tempfile
        from unittest import mock
        from nexus import torrent
        with tempfile.TemporaryDirectory() as d:
            f = Path(d, 's.json')
            import json
            f.write_text(json.dumps({'v': 1, 'installs': junk}))
            with mock.patch.object(torrent, 'STATS', f):
                self.assertEqual(torrent.load_stats(), [])
                c = card(row(), stats=torrent.load_stats())
        self.assertEqual((c['eta'], c['eta_all']), (600, False))

    def test_unknown_original_size_keeps_stage_eta(self):
        c = card(row(original_bytes=None), stats=[sample()])
        self.assertEqual((c['eta'], c['eta_all']), (600, False))
        c = card(row(), stats=[sample(expected=None)])           # ratio 1: still fine
        self.assertTrue(c['eta_all'])

    def test_drive_median_and_fallback(self):
        # Twelve installs on drive A; only the last ten count. Their medians.
        a = [sample('A', at=i, written=GB, expected=GB, install_s=1.0 + 99 * (i < 2))
             for i in range(12)]
        b = [sample('B', at=100, written=10 * GB, expected=10 * GB, install_s=10000.0,
                    finish_s=500.0)]
        learned = P.learned(a + b, 'A')
        self.assertEqual(learned['n'], 10)
        self.assertEqual(learned['rate'], GB / 1.0)
        self.assertEqual(learned['finish_s'], 20.0)
        self.assertEqual(P.learned(a + b, 'B')['rate'], GB / 1000)
        self.assertEqual(P.learned(a + b, 'B')['finish_s'], 500.0)
        # A drive with no installs of its own: every drive's last ten.
        fb = P.learned(a + b, 'Z')
        self.assertEqual(fb['n'], 10)
        self.assertEqual(fb['rate'], GB / 1.0)
        self.assertIsNone(P.learned([], 'A'))
        # ratio: written against the label
        r = P.learned([sample(written=12 * GB, expected=10 * GB)], '1')
        self.assertAlmostEqual(r['ratio'], 1.2)
        # The card picks its install drive's history.
        ids = {'install': 'A', 'download': {}}
        c = card(row(done=True, percent=100.0, state='seeding', eta=None), stats=a + b,
                 drive_ids=ids)
        self.assertEqual(c['eta'], 30 * GB / (GB / 1.0) + 20)
        c = card(row(done=True, percent=100.0, state='seeding', eta=None), stats=a + b,
                 drive_ids={'install': 'B', 'download': {}})
        self.assertEqual(c['eta'], 30 * GB / (GB / 1000) + 500)


class Spark(unittest.TestCase):
    """The sparkline's samples: the download rate while downloading, the
    disk rate while installing; the last 120 s."""
    EMPTY = {'kind': None, 'pts': []}

    def test_spark_push_window(self):
        dl = card(row(rate=5 << 20))
        sp = P.spark_push(self.EMPTY, dl, 1000.0)
        self.assertEqual((sp['kind'], sp['pts']), ('download', [(1000.0, 5 << 20)]))
        for t in (1002.0, 1004.0):
            sp = P.spark_push(sp, dl, t)
        self.assertEqual([p[0] for p in sp['pts']], [1000.0, 1002.0, 1004.0])
        # Only the last 120 s stay; the input is never changed.
        before = sp
        sp = P.spark_push(sp, dl, 1121.0)
        self.assertEqual([p[0] for p in sp['pts']], [1002.0, 1004.0, 1121.0])
        self.assertEqual(len(before['pts']), 3)
        # The same moment twice is one sample.
        self.assertEqual(P.spark_push(sp, dl, 1121.2), sp)
        # Installing: the disk rate, a new series (the download's is dropped).
        inst = card(row(done=True, percent=100.0, install_started=iso(NOW - 300)),
                    prog(rate=90 << 20))
        sp2 = P.spark_push(sp, inst, 1123.0)
        self.assertEqual((sp2['kind'], sp2['pts']), ('disk', [(1123.0, 90 << 20)]))
        # No rate yet: nothing to plot. Paused, queued, ready: no series.
        none = card(row(done=True, percent=100.0, install_started=iso(NOW - 300)),
                    prog(rate=None))
        self.assertEqual(P.spark_push(self.EMPTY, none, 1.0), self.EMPTY)
        for kw in ({'state': 'paused'}, {'state': 'queued'}):
            self.assertEqual(P.spark_push(sp, card(row(**kw)), 1130.0), self.EMPTY)
        # A client that reports no rate counts as 0 B/s while downloading.
        self.assertEqual(P.spark_push(self.EMPTY, card(row(rate=0)), 5.0)['pts'], [(5.0, 0)])


class Forecast(unittest.TestCase):
    def test_one_drive(self):
        ids = {'install': '1', 'download': {'/dl': '1'}}
        cs = P.cards([row()], {}, NOW, set(), drive_ids=ids)
        self.assertEqual(cs[0]['drives'], {'download': '1', 'install': '1'})
        out = P.forecast(cs, [drive('1', '/home', 100 * GB, ['download', 'install'])])
        self.assertEqual(len(out), 1)
        d = out[0]
        self.assertEqual((d['to_write'], d['free_after'], d['short_by'], d['about']),
                         (36 * GB, 64 * GB, 0, True))
        self.assertEqual(d['mount'], '/home')

    def test_two_drives_short_by(self):
        ids = {'install': '2', 'download': {'/dl': '1'}}
        rows = [row(), row(hash='b' * 40, percent=0.0, original_bytes=50 * GB)]
        cs = P.cards(rows, {}, NOW, set(), drive_ids=ids)
        out = {d['id']: d for d in P.forecast(cs, [drive('1', '/dl', 20 * GB, ['download']),
                                                   drive('2', '/games', 70 * GB, ['install'])])}
        self.assertEqual(out['1']['to_write'], 16 * GB)
        self.assertEqual(out['1']['short_by'], 0)
        self.assertEqual(out['2']['to_write'], 80 * GB)
        self.assertEqual((out['2']['free_after'], out['2']['short_by']), (-10 * GB, 10 * GB))
        # A card whose folder has no drive here (a NAS) adds nothing.
        cs = P.cards([row(dir='/nas')], {}, NOW, set(), drive_ids=ids)
        self.assertIsNone(cs[0]['drives']['download'])
        out = P.forecast(cs, [drive('1', '/dl', 20 * GB, ['download'])])
        self.assertEqual(out[0]['to_write'], 0)


class Sections(unittest.TestCase):
    """The Downloads page's sections (w-94): In progress, Ready to play,
    Done recently, Other torrents."""

    def setUp(self):
        self.ready = row(hash='r' * 40, slug='ready-game', done=True, percent=100.0,
                         installed=True, install_started=iso(NOW - 4000),
                         installed_at=iso(NOW - 3600))
        self.going = row()

    def split(self, rows, played=None):
        cs = P.cards(rows, {}, NOW, set())
        return P.sections(cs, rows, played or {})

    def keys(self, cards):
        return [c['hash'] for c in cards]

    def test_progress_follows_client_queue(self):
        def r(h, queue, **kw):
            return row(hash=h * 40, queue=queue, **kw)
        rows = [r('c', 2), r('x', None), r('a', 0), r('b', 1),
                r('i', 5, done=True, percent=100.0, install_started=iso(NOW - 60))]
        s = self.split(rows)
        # The install-stage card first (its download is over), then the
        # downloads in the client's order; unknown positions last.
        self.assertEqual(self.keys(s['progress']), ['i' * 40, 'a' * 40, 'b' * 40, 'c' * 40,
                                                    'x' * 40])
        self.assertEqual(s['progress'][1]['queue'], 0)
        self.assertIsNone(s['progress'][4]['queue'])
        # Stable when positions tie or are missing.
        s = self.split([r('b', None), r('a', None)])
        self.assertEqual(self.keys(s['progress']), ['b' * 40, 'a' * 40])

    def test_ready_moves_to_done_when_played_since(self):
        s = self.split([self.going, self.ready])
        self.assertEqual(self.keys(s['progress']), [H])
        self.assertEqual(self.keys(s['ready']), ['r' * 40])
        self.assertEqual(s['done'], [])
        # Played before the install: still Ready.
        s = self.split([self.going, self.ready], {'ready-game': iso(NOW - 7200)})
        self.assertEqual(self.keys(s['ready']), ['r' * 40])
        # Played since: done with, it moves to Done recently.
        s = self.split([self.going, self.ready], {'ready-game': iso(NOW - 60)})
        self.assertEqual(s['ready'], [])
        self.assertEqual([r['hash'] for r in s['done']], ['r' * 40])

    def test_done_after_24h_until_cleared(self):
        old = {**self.ready, 'installed_at': iso(NOW - 30 * 3600)}
        newer = {**old, 'hash': 'n' * 40, 'installed_at': iso(NOW - 26 * 3600)}
        s = self.split([old, newer])
        self.assertEqual((s['progress'], s['ready']), ([], []))
        self.assertEqual([r['hash'] for r in s['done']], ['n' * 40, 'r' * 40])  # newest first
        s = self.split([{**old, 'history_cleared': iso(NOW - 60)}, newer])
        self.assertEqual([r['hash'] for r in s['done']], ['n' * 40])
        # Cleared before a newer install of the same download: shown again.
        s = self.split([{**old, 'history_cleared': iso(NOW - 40 * 3600)}])
        self.assertEqual([r['hash'] for r in s['done']], ['r' * 40])

    def test_no_installed_at_is_not_history(self):
        s = self.split([row(hash='o' * 40, installed=True, done=True, percent=100.0)])
        self.assertEqual(s['done'], [])

    def test_untracked_and_left_rows_go_to_other(self):
        theirs = row(hash='t' * 40, tracked=False)
        seeding = {**self.ready, 'installed_at': iso(NOW - 30 * 3600), 'state': 'seeding'}
        gone_done = {**seeding, 'hash': 'g' * 40, 'gone': True}
        s = self.split([self.going, theirs, seeding, gone_done])
        self.assertEqual([r['hash'] for r in s['other']], ['t' * 40, 'r' * 40])
        self.assertEqual({r['hash'] for r in s['done']}, {'r' * 40, 'g' * 40})
        # A tracked download that was removed before it finished: other, so
        # it can be forgotten.
        lost = row(hash='l' * 40, gone=True)
        self.assertEqual([r['hash'] for r in self.split([lost])['other']], ['l' * 40])


class Stalled(unittest.TestCase):
    def test_no_new_bytes_20_min(self):
        seen = {}
        c = card(row(eta=None))
        self.assertEqual(P.stalled(seen, [c], NOW), set())
        self.assertEqual(P.stalled(seen, [c], NOW + P.STALL_S - 1), set())
        self.assertEqual(P.stalled(seen, [c], NOW + P.STALL_S), {H})
        # New bytes: the clock starts again.
        moved = card(row(eta=None, percent=41.0))
        self.assertEqual(P.stalled(seen, [moved], NOW + P.STALL_S + 5), set())
        self.assertEqual(P.stalled(seen, [moved], NOW + 2 * P.STALL_S + 5), {H})
        # An ETA means the client expects to finish: not stalled.
        self.assertEqual(P.stalled(seen, [card(row(percent=41.0))], NOW + 3 * P.STALL_S),
                         set())

    def test_unknown_bytes_is_not_stalled(self):
        # A magnet still fetching its metadata has no size: no bytes to compare.
        seen = {}
        c = card(row(eta=None, size=None, repack_bytes=None))
        c['download']['done'] = None
        P.stalled(seen, [c], NOW)
        self.assertEqual(P.stalled(seen, [c], NOW + 2 * P.STALL_S), set())
        self.assertEqual(seen, {})

    def test_store_cards_never_stall(self):
        seen = {}
        c = P.store_cards({'store-gog-1': {
            'hash': 'store-gog-1', 'stage': 'download', 'updated_at': NOW, 'pid': 1,
            'downloaded': 5, 'download_total': 10}}, NOW, {1}, None)[0]
        P.stalled(seen, [c], NOW)
        self.assertEqual(P.stalled(seen, [c], NOW + 2 * P.STALL_S), set())
        self.assertEqual(seen, {})

    def test_paused_or_moving_is_not(self):
        seen = {}
        paused = card(row(state='paused', eta=None))
        P.stalled(seen, [paused], NOW)
        self.assertEqual(P.stalled(seen, [paused], NOW + 2 * P.STALL_S), set())
        self.assertEqual(seen, {})
        c = card(row(eta=None))
        P.stalled(seen, [c], NOW)
        P.stalled(seen, [], NOW + 10)                    # it left the cards
        self.assertEqual(seen, {})


class StoreCards(unittest.TestCase):
    """A store install (--store-install) has no torrent: its card comes from
    its progress file alone, on the store track Download > Prepare > Finish."""
    KEY = 'store-gog-1000002'

    def sp(self, **kw):
        p = {'v': 1, 'hash': self.KEY, 'slug': 'sample-bento', 'stage': 'download',
             'step': 'Downloading the game', 'written': None, 'expected': None, 'rate': None,
             'done': None, 'total': None, 'update': False, 'dest': '/games/sample-bento',
             'started_at': NOW - 300, 'updated_at': NOW - 2, 'pid': 4242, 'source': 'gog',
             'title': 'Sample Bento', 'downloaded': 3 * GB, 'download_total': 4 * GB,
             'download_rate': 50 << 20, 'files_done': 3, 'files_total': 9}
        p.update(kw)
        return p

    def one(self, p, alive=(4242,), now=NOW):
        got = P.store_cards({self.KEY: p}, now, set(alive), 'drv1')
        return got[0] if got else None

    def test_track_weights_and_overall(self):
        t = P._track('prepare', verified=True, frac=0.0, stages=P.STORE_STAGES)
        self.assertEqual([(x['stage'], x['weight'], x['status']) for x in t],
                         [('download', .70, 'done'), ('prepare', .25, 'active'),
                          ('finish', .05, 'todo')])
        self.assertEqual(P.overall({'state': 'installing', 'track': t}), 0.7)
        self.assertEqual(P.track_stages(t), P.STORE_STAGES)

    def test_torrent_track_unchanged(self):
        t = P._track('install', verified=False, frac=0.5)
        self.assertEqual([(x['stage'], x['weight']) for x in t],
                         [('download', .62), ('verify', 0), ('install', .33), ('finish', .05)])
        self.assertEqual(P.track_stages(t), P.STAGES)
        self.assertEqual(P.track_stages(card(row())['track']), P.STAGES)

    def test_download_card(self):
        c = self.one(self.sp())
        self.assertEqual((c['key'], c['hash'], c['store'], c['spec']),
                         ('store:gog:1000002', None, 'gog', 'gog:1000002'))
        self.assertEqual((c['title'], c['slug'], c['stage'], c['state']),
                         ('Sample Bento', 'sample-bento', 'download', 'downloading'))
        self.assertEqual(track(c), {'download': 'active', 'prepare': 'todo', 'finish': 'todo'})
        self.assertEqual(c['download'], {'done': 3 * GB, 'total': 4 * GB, 'rate': 50 << 20,
                                         'eta': GB // (50 << 20)})
        self.assertEqual(c['eta'], GB // (50 << 20))
        self.assertEqual(c['overall'], round(.70 * .75, 4))
        self.assertEqual(c['need'], {'download': GB, 'install': 0})
        self.assertEqual(c['drives'], {'download': 'drv1', 'install': 'drv1'})
        self.assertIn('Sample Bento', P.describe(c))
        self.assertEqual(P.forecast([c], [{'id': 'drv1', 'free': 10 * GB}])[0]['to_write'], GB)

    def test_prepare_then_finish(self):
        c = self.one(self.sp(stage='install', step='Installing'))
        self.assertEqual((c['stage'], c['state'], c['step']), ('prepare', 'installing',
                                                               'Installing'))
        self.assertEqual(track(c), {'download': 'done', 'prepare': 'active', 'finish': 'todo'})
        self.assertEqual(c['need'], {'download': 0, 'install': 0})
        c = self.one(self.sp(stage='finish', step='Adding to your launchers'))
        self.assertEqual((c['stage'], c['state']), ('finish', 'finishing'))
        self.assertEqual(c['overall'], 0.95)

    def test_ready_for_a_day(self):
        end = self.sp(stage='finish', end='installed', reason=None, ended_at=NOW - 60,
                      updated_at=NOW - 60, installed_at=iso(NOW - 60))
        c = self.one(end, alive=())
        self.assertEqual((c['state'], c['stage'], c['overall']), ('ready', 'ready', 1.0))
        self.assertEqual(c['installed_at'], iso(NOW - 60))
        self.assertEqual(set(track(c).values()), {'done'})
        self.assertIsNone(self.one(end, alive=(), now=NOW + P.READY_HOURS * 3600 + 1))
        self.assertIsNone(self.one(dict(end, installed_at=None), alive=()))

    def test_failed_keeps_reason(self):
        c = self.one(self.sp(end='failed', reason='disk', ended_at=NOW - 60,
                             updated_at=NOW - 60), alive=())
        self.assertEqual((c['state'], c['reason'], c['stage']), ('failed', 'disk', 'download'))
        self.assertEqual(c['step'], P.FAILED_STEPS['disk'])
        self.assertEqual(track(c)['download'], 'failed')
        c = self.one(self.sp(stage='install', end='failed', reason='cancelled',
                             ended_at=NOW - 60), alive=())
        self.assertEqual((c['stage'], c['reason']), ('prepare', 'cancelled'))
        c = self.one(self.sp(stage=None, end='failed', reason='weird', ended_at=NOW - 60))
        self.assertEqual((c['stage'], c['step']), ('download', P.FAILED_STEPS['error']))

    def test_dead_file_is_stopped(self):
        for p, alive in ((self.sp(), ()), (self.sp(updated_at=NOW - 600), (4242,))):
            c = self.one(p, alive=alive)
            self.assertEqual((c['state'], c['reason']), ('failed', 'stopped'))
        self.assertIsNone(self.one(self.sp(updated_at=NOW - 2 * 86400), alive=()))
        got = P.store_cards({'a' * 40: prog(), 'junk': 5, self.KEY: 'x'}, NOW, {4242}, None)
        self.assertEqual(got, [])                       # torrents and junk are not store cards

    def test_discarded_install_drops_its_failed_card(self):
        # `kept`: the store keys whose folder (marker) is still there. A
        # failed or stopped card without one has nothing to resume; Ready stays.
        failed = self.sp(end='failed', reason='error', ended_at=NOW - 60)
        stopped = self.sp(updated_at=NOW - 600)
        ready = self.sp(end='installed', ended_at=NOW - 60, installed_at=iso(NOW - 60))
        for p in (failed, stopped):
            got = P.store_cards({self.KEY: p}, NOW, set(), None, kept=set())
            self.assertEqual(got, [])
            got = P.store_cards({self.KEY: p}, NOW, set(), None, kept={self.KEY})
            self.assertEqual(got[0]['state'], 'failed')
            self.assertEqual(len(P.store_cards({self.KEY: p}, NOW, set(), None)), 1)  # unknown
        got = P.store_cards({self.KEY: ready}, NOW, set(), None, kept=set())
        self.assertEqual(got[0]['state'], 'ready')
        live = P.store_cards({self.KEY: self.sp()}, NOW, {4242}, None, kept=set())
        self.assertEqual(live[0]['state'], 'downloading')    # its folder may not exist yet

    def test_update_card(self):
        c = self.one(self.sp(stage='install', step='Installing', update=True))
        self.assertIs(c['update'], True)
        self.assertEqual((c['stage'], c['state'], c['step']), ('prepare', 'installing',
                                                               'Updating'))
        c = self.one(self.sp(update=True))                     # fetching only what changed
        self.assertEqual((c['state'], c['step'], c['update']),
                         ('downloading', 'Downloading the game', True))
        c = self.one(self.sp(update=True, end='failed', reason='error', ended_at=NOW - 60),
                     alive=())
        self.assertEqual((c['state'], c['update']), ('failed', True))
        self.assertIs(self.one(self.sp())['update'], False)
        self.assertIs(P.waiting_card('gog:1', 'T', 't')['update'], False)

    def test_waiting_card(self):
        c = P.waiting_card('gog:1000002', 'Sample Bento', 'sample-bento')
        self.assertEqual((c['key'], c['hash'], c['spec'], c['store']),
                         ('store:gog:1000002', None, 'gog:1000002', 'gog'))
        self.assertEqual((c['state'], c['stage'], c['overall']), ('waiting', 'download', 0.0))
        self.assertEqual(track(c), {'download': 'todo', 'prepare': 'todo', 'finish': 'todo'})
        self.assertEqual(c['need'], {'download': 0, 'install': 0})

    def test_sections_mix_store_and_torrent(self):
        store = self.one(self.sp())
        ready = self.one(self.sp(end='installed', ended_at=NOW - 60,
                                 installed_at=iso(NOW - 60)), alive=())
        rows = [row()]
        got = P.sections(P.cards(rows, {}, NOW, set()) + [store, ready], rows, {})
        self.assertEqual([c['key'] for c in got['progress']],
                         [f'torrent:{H}', 'store:gog:1000002'])
        self.assertEqual([c['key'] for c in got['ready']], ['store:gog:1000002'])
        self.assertEqual(got['other'], [])
        played = P.sections([ready], [], {'sample-bento': iso(NOW)})
        self.assertEqual(played['ready'], [])
        self.assertNotIn('hash:None', P.deal_index([store]))


class GrabFit(unittest.TestCase):
    PAGE = {'size_bytes': 10 * GB, 'original_bytes': 30 * GB, 'dest': '/home/u/dl',
            'free_bytes': 100 * GB, 'dest_drive': '1', 'dest_mount': '/home',
            'install_dest': '/home/u/Games', 'install_free': 100 * GB, 'install_drive': '1',
            'install_mount': '/home', 'committed': {'1': 65 * GB}}

    def test_same_drive_sums(self):
        fit = P.grab_fit(self.PAGE)
        self.assertTrue(fit['same'])
        self.assertEqual(len(fit['drives']), 1)
        d = fit['drives'][0]
        self.assertEqual((d['where'], d['need'], d['free'], d['committed'], d['short_by']),
                         ('/home', 40 * GB, 100 * GB, 65 * GB, 5 * GB))
        self.assertEqual(fit['short_by'], 5 * GB)
        self.assertEqual(P.grab_fit({**self.PAGE, 'committed': None})['short_by'], 0)

    def test_install_drive_short(self):
        page = {**self.PAGE, 'install_drive': '2', 'install_mount': '/games',
                'install_free': 20 * GB, 'committed': {'2': 5 * GB}}
        fit = P.grab_fit(page)
        self.assertFalse(fit['same'])
        dl, inst = fit['drives']
        self.assertEqual((dl['where'], dl['role'], dl['need'], dl['short_by']),
                         ('/home', 'download', 10 * GB, 0))
        self.assertEqual((inst['where'], inst['role'], inst['need'], inst['short_by']),
                         ('/games', 'install', 30 * GB, 15 * GB))
        self.assertEqual(fit['short_by'], 15 * GB)
        # An older CLI's page (no install keys): the download alone.
        old = {k: self.PAGE[k] for k in ('size_bytes', 'dest', 'free_bytes')}
        fit = P.grab_fit({**old, 'free_bytes': 1 * GB})
        self.assertEqual([(d['where'], d['need'], d['short_by']) for d in fit['drives']],
                         [('/home/u/dl', 10 * GB, 9 * GB)])

    def test_unknown_original_size(self):
        fit = P.grab_fit({**self.PAGE, 'original_bytes': None, 'committed': {}})
        d = fit['drives'][0]
        self.assertEqual((d['need'], d['short_by'], fit['install_known']), (10 * GB, 0, False))
        self.assertTrue(P.grab_fit(self.PAGE)['install_known'])
        # Free space unknown (no client, a folder that isn't here): no verdict.
        fit = P.grab_fit({'size_bytes': 10 * GB, 'dest': None, 'free_bytes': None})
        self.assertEqual((fit['drives'], fit['short_by']), ([], 0))


class GetIt(unittest.TestCase):
    """w-193: Get it starts at once when it fits, else asks in the sheet."""
    PAGE = {**GrabFit.PAGE, 'committed': {}, 'magnets': 1, 'client': 'transmission',
            'hv': None}
    MATCH = {'slug': 'test-game', 'confidence': 'exact'}

    def test_goes_when_it_fits(self):
        self.assertEqual(P.get_it_plan(self.PAGE, self.MATCH), ('go', None))
        # Free space unknown (an older CLI's page): nothing says it's short.
        page = {'size_bytes': 10 * GB, 'magnets': 1, 'client': 'qbittorrent'}
        self.assertEqual(P.get_it_plan(page, self.MATCH), ('go', None))

    def test_asks_when_short(self):
        page = {**self.PAGE, 'committed': {'1': 65 * GB}}
        self.assertEqual(P.get_it_plan(page, self.MATCH), ('ask', 'short'))

    def test_asks_for_guess_and_hv(self):
        self.assertEqual(P.get_it_plan(self.PAGE, {**self.MATCH, 'confidence': 'close'}),
                         ('ask', 'guess'))
        self.assertEqual(P.get_it_plan(self.PAGE, {'slug': 'x'}), ('ask', 'guess'))
        self.assertEqual(P.get_it_plan({**self.PAGE, 'hv': 'both'}, self.MATCH), ('ask', 'hv'))
        self.assertEqual(P.get_it_plan(self.PAGE, {**self.MATCH, 'hv': 'hv'}), ('ask', 'hv'))

    def test_asks_without_client_or_magnet(self):
        self.assertEqual(P.get_it_plan({**self.PAGE, 'client': None}, self.MATCH),
                         ('ask', 'no_client'))
        self.assertEqual(P.get_it_plan({**self.PAGE, 'magnets': 0}, self.MATCH),
                         ('ask', 'no_magnet'))
        # No client comes first: nothing else can be done about it.
        self.assertEqual(P.get_it_plan({**self.PAGE, 'client': None, 'magnets': 0,
                                        'hv': 'hv'}, {'slug': 'x'}), ('ask', 'no_client'))


class DealIndex(unittest.TestCase):
    def test_keys_by_appid_slug_hash(self):
        a = {'hash': 'a' * 40, 'appid': '10', 'slug': 'one', 'state': 'ready'}
        b = {'hash': 'b' * 40, 'appid': None, 'slug': 'two', 'state': 'downloading'}
        c = {'hash': 'c' * 40, 'appid': 10, 'slug': 'one', 'state': 'installing'}
        idx = P.deal_index([a, b])
        self.assertIs(idx['appid:10'], a)               # torrents.json keeps "10"
        self.assertIs(idx['slug:one'], a)
        self.assertIs(idx['slug:two'], b)
        self.assertIs(idx['hash:' + 'b' * 40], b)
        self.assertNotIn('appid:None', idx)
        # A game grabbed again: the one on its way wins over the Ready one.
        idx = P.deal_index([c, a])
        self.assertIs(idx['appid:10'], c)
        self.assertIs(idx['slug:one'], c)
        self.assertIs(idx['hash:' + 'a' * 40], a)
        self.assertEqual(P.deal_index([]), {})

    def test_installed_card_keeps_its_repack_slug(self):
        # The install renames the card's slug to the library's: Get it
        # remembered the repack's (torrents.json repack_slug), so a FitGirl
        # catalogue row still finds it.
        r = row(installed=True, installed_at=iso(NOW - 60), slug='lib-game',
                repack_slug='test-game', done=True, percent=100.0)
        c = P.cards([r], {}, NOW, set())[0]
        self.assertEqual((c['slug'], c['repack_slug']), ('lib-game', 'test-game'))
        idx = P.deal_index([c])
        self.assertIs(idx['slug:test-game'], c)
        self.assertIs(idx['slug:lib-game'], c)
        self.assertIsNone(P.cards([row()], {}, NOW, set())[0]['repack_slug'])   # older rows


def game(slug, gb, *, drive='1', last=None, installed='2026-01-01T00:00:00', saves='found',
         blocked=None):
    """A library game as `--make-room` hands it to room_plan."""
    return {'slug': slug, 'title': slug.title(), 'drive': drive, 'bytes': gb * GB,
            'last_played': last, 'installed_at': installed, 'saves': saves,
            'blocked': blocked}


class RoomPlan(unittest.TestCase):
    """Make room before an install (w-192): which games to remove so a
    drive's shortfall is covered, least recently played first."""

    def plan(self, games, need_gb, drive='1'):
        return P.room_plan(games, [{'drive': drive, 'need': need_gb * GB}])[0]

    def test_least_recently_played_first_until_covered(self):
        games = [game('new', 30, last='2026-11-01T00:00:00'),
                 game('old', 10, last='2025-01-01T00:00:00'),
                 game('mid', 10, last='2026-03-01T00:00:00')]
        d = self.plan(games, 15)
        self.assertEqual(d['picks'], ['old', 'mid'])
        self.assertEqual((d['freed'], d['uncovered']), (20 * GB, 0))
        # every game on the drive is listed, in the order they'd be picked
        self.assertEqual([r['slug'] for r in d['rows']], ['old', 'mid', 'new'])
        self.assertEqual([r['pick'] for r in d['rows']], [True, True, False])

    def test_never_played_first_oldest_install(self):
        games = [game('played', 50, last='2020-01-01T00:00:00'),
                 game('fresh', 5, installed='2026-10-01T00:00:00', saves='none'),
                 game('stale', 5, installed='2025-10-01T00:00:00', saves='none')]
        d = self.plan(games, 4)
        self.assertEqual(d['picks'], ['stale'])
        self.assertEqual([r['slug'] for r in d['rows']], ['stale', 'fresh', 'played'])

    def test_drops_a_redundant_pick(self):
        # 'a' then 'b' covers 10 GB, but 'b' alone does too: 'a' goes back.
        games = [game('a', 5, last='2025-01-01T00:00:00'),
                 game('b', 20, last='2026-01-01T00:00:00')]
        d = self.plan(games, 10)
        self.assertEqual((d['picks'], d['freed']), (['b'], 20 * GB))

    def test_running_busy_downloading_and_steam_never_picked(self):
        games = [game('run', 50, blocked='running'), game('busy', 50, blocked='busy'),
                 game('dl', 50, blocked='downloading'), game('steam', 50, blocked='steam'),
                 game('ok', 5, last='2026-06-01T00:00:00')]
        d = self.plan(games, 40)
        self.assertEqual(d['picks'], ['ok'])
        self.assertEqual(d['uncovered'], 35 * GB)
        why = {r['slug']: r['why'] for r in d['rows']}
        self.assertEqual((why['run'], why['busy'], why['dl'], why['steam'], why['ok']),
                         ('running', 'busy', 'downloading', 'steam', None))

    def test_other_drive_frees_nothing(self):
        games = [game('there', 100, drive='2'), game('here', 5)]
        d = self.plan(games, 20)
        self.assertEqual((d['picks'], d['freed'], d['uncovered']), (['here'], 5 * GB, 15 * GB))
        self.assertEqual([r['slug'] for r in d['rows']], ['here'])
        other = P.room_plan(games, [{'drive': '1', 'need': 1 * GB},
                                    {'drive': '2', 'need': 1 * GB}])
        self.assertEqual([x['drive'] for x in other], ['1', '2'])
        self.assertEqual(other[1]['picks'], ['there'])

    def test_uncoverable_reports_the_rest(self):
        d = self.plan([game('a', 3), game('b', 4)], 20)
        self.assertEqual(sorted(d['picks']), ['a', 'b'])
        self.assertEqual((d['freed'], d['uncovered']), (7 * GB, 13 * GB))
        d = self.plan([], 20)
        self.assertEqual((d['picks'], d['freed'], d['uncovered'], d['rows']),
                         ([], 0, 20 * GB, []))

    def test_no_saves_listed_unticked(self):
        games = [game('nosave', 50, last='2020-01-01T00:00:00', saves='none'),
                 game('unknown', 50, last='2020-02-01T00:00:00', saves='unknown'),
                 game('kept', 10, last='2026-01-01T00:00:00')]
        d = self.plan(games, 30)
        self.assertEqual(d['picks'], ['kept'])
        rows = {r['slug']: r for r in d['rows']}
        self.assertEqual((rows['nosave']['why'], rows['nosave']['pick']), ('no saves', False))
        self.assertEqual((rows['unknown']['why'], rows['unknown']['pick']),
                         ('saves unknown', False))
        # never played: nothing to lose, so it can be picked without saves
        d = self.plan([game('new', 50, saves='unknown')], 30)
        self.assertEqual(d['picks'], ['new'])

    def test_recycle_bin_frees_nothing(self):
        # A Windows game with no uninstaller goes to the Recycle Bin: its
        # space comes back only when the bin is emptied, so it isn't counted.
        games = [game('binned', 50, last='2020-01-01T00:00:00'),
                 game('real', 10, last='2026-01-01T00:00:00')]
        games[0]['trash'] = True
        d = self.plan(games, 8)
        self.assertEqual((d['picks'], d['freed']), (['real'], 10 * GB))
        rows = {r['slug']: r for r in d['rows']}
        self.assertEqual((rows['binned']['why'], rows['binned']['trash']), ('recycle bin', True))
        self.assertFalse(rows['binned']['pick'])

    def test_margin_is_2gb_or_ten_percent(self):
        self.assertEqual(P.room_need(5 * GB, 10 * GB), 7 * GB)
        self.assertEqual(P.room_need(5 * GB, 100 * GB), 15 * GB)
        self.assertEqual(P.room_need(5 * GB, None), 7 * GB)
        self.assertEqual(P.room_need(0, 100 * GB), 0)


if __name__ == '__main__':
    unittest.main()


class StoreKeys(unittest.TestCase):
    """Progress files are keyed by a torrent hash or, for a store install,
    store-<store>-<id>; the file's `hash` field holds the key either way."""

    def setUp(self):
        from nexus import torrent
        self.T = torrent
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.pipe = Path(tmp.name, 'pipeline')
        p = mock.patch.object(torrent, 'PIPELINE_DIR', self.pipe)
        p.start()
        self.addCleanup(p.stop)

    def test_store_key_round_trip(self):
        T = self.T
        key = 'store-gog-1000002'
        T.write_progress(key, {'hash': key, 'stage': 'download', 'updated_at': 1})
        self.assertEqual(T.load_progress()[key]['stage'], 'download')
        T.clear_progress(key)
        T.clear_progress(key)
        self.assertEqual(T.load_progress(), {})
        for bad in ('store-gog-', 'store-GOG-1', '../x', 'store-gog-a/b', 'abc', ''):
            with self.assertRaises(T.TorrentError):
                T.write_progress(bad, {})
        (self.pipe / 'store-gog-x y.json').write_text('{}')      # not a key: not listed
        self.assertEqual(T.load_progress(), {})

    def test_hash_files_unchanged(self):
        T = self.T
        h = 'a' * 40
        T.write_progress(h, {'hash': h, 'stage': 'install'})
        self.assertTrue((self.pipe / f'{h}.json').exists())
        self.assertEqual(list(T.load_progress()), [h])
        with self.assertRaises(T.TorrentError):
            T.check_hash('store-gog-1')                     # check_hash stays hash-only
        self.assertEqual(json.loads((self.pipe / f'{h}.json').read_text())['hash'], h)
