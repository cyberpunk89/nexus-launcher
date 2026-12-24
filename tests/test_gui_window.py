"""MainWindow smoke tests: page registry, top-bar navigation, the shared
details panel, Home's rows. Offscreen with the CLI stubbed out, so nothing
runs, nothing is fetched and the user's prefs are never written."""

import json
import os
import sys
import threading
import time
import unittest
from types import SimpleNamespace
from datetime import datetime, timedelta
from unittest import mock

import tests.sandbox  # noqa: E402,F401  (HOME -> a temp dir; before any nexus import)

try:
    from test_gui_layout import nx, stop_leftovers, drop, flush_deletes, check_no_leaked_windows
except ImportError:             # run as tests.<module>
    from tests.test_gui_layout import nx, stop_leftovers, drop, flush_deletes, check_no_leaked_windows
from tests.patching import linux_features, patch_gui, set_gui  # noqa: E402
from tests.oskind import linux_only  # noqa: E402

if nx is not None:
    from PyQt6.QtCore import Qt, QPoint
    from nexus.gui.foryou import strip_count
    from nexus.gui.theme import scaled, SP, STAGE_BTN_H
    from PyQt6.QtGui import QFont, QFontMetrics, QShortcut
    from PyQt6.QtTest import QTest
    from PyQt6.QtWidgets import QApplication, QLabel, QMenu, QPushButton, QRadioButton, QWidget
    from nexus import features, winfocus
    from nexus.gui.shelfedit import ShelfForm


def p_can_undo(d):
    return d.panel.btn_undo.isEnabled()


def focus_and_reveal_like(w):
    """What a pad's move does: focus, and scroll it into view."""
    from nexus.gui.input import focus_and_reveal
    focus_and_reveal(w)
    QApplication.processEvents()


def _more(win, kind):
    """Select the card and open its More menu (w-159): its radios and buttons by text."""
    d = win.dashboard
    d.select(kind)
    d.widgets[kind].btn_more.click()
    return {b.text(): b for b in d.more_menu.card.findChildren((QRadioButton, QPushButton))
            if not b.isHidden()}


def fake_games():
    return [
        {'slug': 'alpha', 'display_name': 'Alpha', 'source': 'nexus', 'launcher': '/a',
         'last_played': '2026-09-30T10:00:00', 'playtime_minutes': 120,
         'added_at': '2026-09-01T10:00:00'},
        {'slug': 'steam-1', 'display_name': 'Beta', 'source': 'steam', 'appid': 1,
         'launcher': 'steam://rungameid/1', 'last_played': '2026-09-29T10:00:00'},
        {'slug': 'gamma', 'display_name': 'Gamma', 'source': 'nexus', 'launcher': '/g',
         'update_pending': True},
    ]


CRASH_ID = '20261105T120000Z-abcd'


def fake_report_cli(url_clip=None, calls=None, relay=None, send=None, sent=None, similar=None):
    """cli_json for the Report page: canned answers per flag, at once."""
    lines = [{'n': 1, 'group': 'error', 'text': 'Type: KeyError'},
             {'n': 2, 'group': 'app', 'text': 'Version: 0.5.3'},
             {'n': 3, 'group': 'system', 'text': 'OS: Test Linux'},
             {'n': 4, 'group': 'proton_log', 'text': 'err:module: x'}]
    groups = [('error', 'Error'), ('app', 'App'), ('system', 'System'),
              ('proton_log', 'Proton log tail')]

    def preview(args):
        excl = next((a.split('=', 1)[1] for a in args if a.startswith('--exclude=')), None)
        out = ['proton_log'] if excl is None else [g for g in excl.split(',') if g]
        removed = {int(a.split('=', 1)[1]) for a in args if a.startswith('--remove-line=')}
        return {'draft': 'abcdef012345', 'title': '[crash] KeyError', 'body': 'BODY',
                'length': 4,
                'lines': [dict(ln, included=ln['group'] not in out, removed=ln['n'] in removed)
                          for ln in lines],
                'groups': [{'key': k, 'label': lab, 'lines': 1, 'included': k not in out,
                            'default': k != 'proton_log'} for k, lab in groups]}

    def cli(args, cb, *_a, **_k):
        if calls is not None:
            calls.append(list(args))
        flag = args[0]
        if flag == '--report-pending':
            cb({'reports': [{'id': CRASH_ID, 'kind': 'game-failure', 'type': 'KeyError',
                             'signature': 'abc', 'count': 2, 'first': '2026-11-05T12:00:00Z',
                             'last': '2026-11-05T12:00:00Z', 'version': '0.5.3',
                             'edition': 'linux'}]}, '')
        elif flag == '--report-collect':
            cb({'draft': 'abcdef012345', 'title': '[crash] KeyError', 'kind': 'game-failure',
                'groups': [k for k, _ in groups], 'default_exclude': ['proton_log']}, '')
        elif flag == '--report-preview':
            cb(preview(args), '')
        elif flag == '--report-url':
            cb({'draft': 'abcdef012345', 'title': 't',
                'url': 'https://github.com/o/r/issues/new?template=bug.yml',
                'clipboard': url_clip}, '')
        elif flag == '--report-dismiss':
            cb({'dismissed': True}, '')
        elif flag == '--report-status':
            cb(relay if relay is not None else {'enabled': True, 'mode': 'hold',
                                                'url': 'https://relay.invalid'}, '')
        elif flag == '--report-send':
            cb(send or {'status': 'filed', 'where': 'inbox', 'issue': None}, '')
        elif flag == '--report-sent':
            cb({'reports': sent or []}, '')
        elif flag == '--report-sent-remove':
            cb({'removed': True}, '')
        elif flag == '--report-similar':
            cb({'match': similar}, '')
        else:
            cb(None, 'not faked')
    return cli


def _iso_ago(now, seconds):
    from datetime import datetime
    return datetime.fromtimestamp(now - seconds).isoformat(timespec='seconds')


@unittest.skipIf(nx is None, "PyQt6 not available")
class Pure(unittest.TestCase):
    def test_shelf_page_target(self):
        f = nx.shelf_page_target
        self.assertEqual(f(0, 0, 500, 162, 1), 0)              # nothing to scroll
        self.assertEqual(f(0, 1000, 500, 162, 1), 486)         # three whole tiles
        self.assertEqual(f(486, 1000, 500, 162, -1), 0)
        self.assertEqual(f(900, 1000, 500, 162, 1), 1000)      # clamped at the end
        self.assertEqual(f(0, 1000, 100, 162, 1), 162)         # at least one tile
        self.assertEqual(f(10, 1000, 300, 0, 1), 310)          # no pitch: a viewport

    def test_downloads_notes_and_finishing(self):
        from nexus.gui.downloads import finishing, others_note
        from pathlib import Path
        home = str(Path.home())
        self.assertEqual(others_note({'config_dir': '/x'}), '')
        note = others_note({'config_dir': home + '/.config/transmission-daemon', 'others': [
            {'name': 'transmission-qt', 'pid': 2, 'config_dir': home + '/.config/transmission'}]})
        self.assertIn("transmission-qt (~/.config/transmission)", note)
        self.assertIn("follows the one in ~/.config/transmission-daemon, so its", note)
        row = {'state': 'downloading', 'eta': 12, 'done': False}
        self.assertTrue(finishing([row]))
        self.assertFalse(finishing([dict(row, eta=60)]))
        self.assertFalse(finishing([dict(row, eta=None)]))
        self.assertFalse(finishing([dict(row, state='paused')]))
        self.assertFalse(finishing([dict(row, done=True)]))

    def test_deal_status_lines(self):
        """w-193: what a deal surface shows for its pipeline card."""
        import time as _t
        from nexus import pipeline
        from nexus.gui.downloads import deal_status
        now = _t.time()
        base = {'hash': 'a' * 40, 'title': 'Test Game', 'slug': 'test-game', 'appid': '10',
                'tracked': True, 'auto_install': True, 'percent': 42.0, 'done': False,
                'state': 'downloading', 'rate': 5 << 20, 'eta': 600, 'size': 10 << 30,
                'original_bytes': 30 << 30}

        def st(prog=None, **kw):
            row = {**base, **kw}
            c = pipeline.cards([row], {row['hash']: prog} if prog else {}, now, {4242})[0]
            return deal_status(c)

        def acts(s):
            return [a for a, _t in s['actions']]
        s = st()
        self.assertEqual((s['text'], s['primary'], s['moving']),
                         ("Downloading 42% · Download done in about 10 min", None, True))
        self.assertEqual(acts(s), ['pause', 'cancel'])
        self.assertEqual(dict(s['actions'])['cancel'], "Cancel…")
        self.assertEqual(s['chip'], ('cancel', "Cancel…"))     # Cancel on the card itself
        self.assertAlmostEqual(s['frac'], 0.42 * 0.62, places=3)   # the slim bar
        s = st(state='paused')
        self.assertEqual((s['text'], s['primary'], s['moving']),
                         ("Paused at 42%", ('resume', "Resume"), False))
        self.assertEqual(acts(s), ['resume', 'cancel'])
        self.assertEqual(s['chip'], ('resume', "Resume"))
        self.assertIsNotNone(s['frac'])
        s = st(done=True, percent=100.0, auto_install=False, state='seeding')
        self.assertEqual((s['text'], s['primary']), ("Downloaded", ('install', "Install")))
        self.assertNotIn('cancel', acts(s))               # only while it downloads
        prog = {'stage': 'install', 'step': 'Unpacking', 'written': 12 << 30,
                'expected': 30 << 30, 'rate': 100 << 20, 'update': False,
                'started_at': now - 60, 'updated_at': now - 1, 'pid': 4242}
        s = st(prog, done=True, percent=100.0, install_started='2026-01-01T00:00:00')
        self.assertEqual((s['text'], s['primary'], s['moving']),
                         ("Installing 40% · Done in about 3 min, est.", None, True))
        self.assertEqual((acts(s), s['chip']), ([], None))
        s = st(done=True, percent=100.0, installed=True,
               installed_at=datetime.fromtimestamp(now - 60).isoformat())
        self.assertEqual((s['text'], s['primary'], s['moving']),
                         ("Ready to play", ('play', "Play"), False))
        self.assertEqual(acts(s), ['play', 'show'])
        self.assertIsNone(s['frac'])
        started = datetime.fromtimestamp(now - 120).isoformat()
        s = st(done=True, percent=100.0, install_started=started,
               install_failed=datetime.fromtimestamp(now - 60).isoformat(),
               install_failed_reason='disk')
        self.assertEqual((s['text'], s['primary']),
                         ("Not enough space to install", ('room', "Make room…")))
        self.assertEqual(acts(s), ['room', 'retry'])
        c = pipeline.cards([{**base, 'done': True, 'percent': 100.0, 'install_started': started,
                             'install_failed': datetime.fromtimestamp(now - 60).isoformat()}],
                           {}, now, set())[0]
        self.assertIn('log', [a for a, _t in deal_status(c, has_log=True)['actions']])
        self.assertNotIn('log', [a for a, _t in deal_status(c)['actions']])
        s = st(error='tracker down')
        self.assertEqual((s['text'], s['primary']), ("Download error", ('resume', "Try again")))
        self.assertIn('cancel', acts(s))
        self.assertTrue(st(state='queued')['moving'])

    def test_theatre_rows_per_source(self):
        import time as _t
        now = _t.time()
        mono = _t.monotonic()

        def job(slug, state, **kw):
            j = nx.Job(['x'], f"Installing {slug}", slug, 'install', slug.title())
            j.state = state
            for k, v in kw.items():
                setattr(j, k, v)
            return j
        run = job('run', 'running', progress=(1, 4), step="Unpacking")
        q1, q2 = job('q1', 'queued'), job('q2', 'queued')
        bad = job('bad', 'failed', ended=mono - 60, step="Failed (exit 1)")
        old = job('old', 'failed', ended=mono - 90000, step="Failed (exit 1)")
        torrents = [
            {'hash': 'h1', 'name': 'Downloading', 'tracked': True, 'percent': 40, 'rate': 5e6,
             'eta': 600},
            {'hash': 'h2', 'name': 'Paused', 'tracked': True, 'percent': 10, 'state': 'paused'},
            {'hash': 'h3', 'name': 'Finished', 'tracked': True, 'done': True, 'path': '/p'},
            {'hash': 'h4', 'name': 'Installed', 'tracked': True, 'done': True, 'installed': True},
            {'hash': 'h5', 'name': 'Not mine', 'percent': 5},
            {'hash': 'h6', 'name': 'Queued', 'tracked': True, 'percent': 0, 'state': 'queued'}]
        games = [{'slug': 'steam-1', 'display_name': 'Beta', 'installing': {'done': 50, 'total': 200}},
                 {'slug': 'heroic', 'display_name': 'Heroic', 'installing': {'done': 0, 'total': 0}},
                 {'slug': 'done1', 'display_name': 'Fresh', 'last_played': ''},
                 {'slug': 'played', 'display_name': 'Played',
                  'last_played': '2999-01-01T00:00:00'},
                 {'slug': 'run', 'display_name': 'Run', 'installing': {'done': 1, 'total': 2}}]
        ready_at = {'done1': now - 60, 'played': now - 60, 'stale': now - 90000}
        rows = nx.theatre_rows(torrents, [run, q1, q2, bad, old], games, ready_at, now, mono)
        by = {r['key']: r for r in rows}
        self.assertEqual([r['group'] for r in rows],
                         sorted((r['group'] for r in rows),
                                key=('ready', 'progress', 'queue').index))
        self.assertEqual(by['game:done1']['primary'], 'play')
        self.assertNotIn('game:played', by)                  # played since it finished
        self.assertNotIn('game:stale', by)
        self.assertEqual(by['torrent:h3']['primary'], 'install')
        self.assertEqual(by['torrent:h3']['group'], 'ready')
        self.assertNotIn('torrent:h4', by)                   # installed: it's a game now
        self.assertNotIn('torrent:h5', by)                   # not added by Nexus
        self.assertEqual((by['torrent:h1']['primary'], by['torrent:h1']['big']), ('pause', '10 min left'))
        self.assertEqual((by['torrent:h2']['primary'], by['torrent:h2']['paused']), ('resume', True))
        self.assertEqual(by['torrent:h6']['group'], 'queue')
        self.assertEqual(by[f'job:{id(run)}']['big'], "25%")
        self.assertEqual(by[f'job:{id(q1)}']['big'], "#1 in line")
        self.assertEqual(by[f'job:{id(q2)}']['big'], "#2 in line")
        self.assertEqual(by[f'job:{id(bad)}']['primary'], 'retry')
        self.assertNotIn(f'job:{id(old)}', by)               # a day old: gone
        self.assertEqual(by['game:steam-1']['big'], "25%")
        self.assertEqual(by['game:heroic']['frac'], None)    # no total: a busy bar
        self.assertNotIn('game:run', [k for k in by if by[k]['kind'] == 'game'
                                      and by[k]['group'] == 'progress'])   # its install job has it

    def test_theatre_rows_from_pipeline_cards(self):
        import time as _t
        from nexus import pipeline
        now, mono = _t.time(), _t.monotonic()

        def raw(h, **kw):
            r = {'hash': h, 'name': h.upper(), 'title': h.title(), 'slug': h, 'tracked': True,
                 'percent': 40.0, 'state': 'downloading', 'rate': 5e6, 'eta': 600,
                 'size': 4 << 30, 'repack_bytes': 4 << 30}
            r.update(kw)
            return r
        torrents = [raw('dl'), raw('pa', state='paused'), raw('qu', state='queued', percent=0),
                    raw('fin', done=True, percent=100.0, path='/p'),
                    raw('rdy', done=True, percent=100.0, installed=True,
                        installed_at=_iso_ago(now, 60))]
        cards = pipeline.cards(torrents, {}, now, set())
        job = nx.Job(['x', '--from-torrent', 'fin'], "Installing Fin", 'fin', 'install', 'Fin')
        job.state = 'running'
        job.progress = (1, 4)
        games = [{'slug': 'rdy', 'display_name': 'Rdy'}, {'slug': 'zzz', 'display_name': 'Zzz'}]
        ready_at = {'rdy': now - 30, 'zzz': now - 30}
        rows = nx.theatre_rows(torrents, [job], games, ready_at, now, mono, cards=cards)
        by = {r['key']: r for r in rows}
        for h in ('dl', 'pa', 'qu', 'fin', 'rdy'):
            self.assertEqual(by[f'torrent:{h}']['kind'], 'card', h)
        self.assertEqual(by['torrent:dl']['group'], 'progress')
        self.assertTrue(by['torrent:dl']['big'].endswith('%'))
        self.assertEqual(by['torrent:dl']['primary'], 'pause')
        self.assertTrue(by['torrent:dl']['track'])
        self.assertEqual(by['torrent:pa']['primary'], 'resume')
        self.assertTrue(by['torrent:pa']['paused'])
        self.assertEqual(by['torrent:qu']['group'], 'queue')
        self.assertEqual((by['torrent:fin']['group'], by['torrent:fin']['primary']),
                         ('ready', 'install'))
        self.assertEqual((by['torrent:rdy']['big'], by['torrent:rdy']['group'],
                          by['torrent:rdy']['primary']), ("Ready", 'ready', 'play'))
        self.assertNotIn('game:rdy', by)                     # its Ready card has it
        self.assertIn('game:zzz', by)                        # no card: still a game row
        self.assertFalse([r for r in rows if r['kind'] == 'job'])   # the card shows the install
        self.assertEqual(by['torrent:dl']['ref']['hash'], 'dl')
        self.assertEqual([r['group'] for r in rows],
                         sorted((r['group'] for r in rows),
                                key=('ready', 'progress', 'queue').index))

    def test_theatre_rows_store_card_hides_its_job(self):
        import time as _t
        from nexus import pipeline
        now, mono = _t.time(), _t.monotonic()
        key = 'store-gog-1000002'
        prog = {'hash': key, 'stage': 'download', 'updated_at': now, 'pid': 7,
                'downloaded': 1 << 30, 'download_total': 4 << 30, 'title': 'Sample Bento',
                'slug': 'sample-bento'}
        torrent = {'hash': 'dl', 'name': 'Dl', 'title': 'Dl', 'slug': 'dl', 'tracked': True,
                   'percent': 40.0, 'state': 'downloading', 'size': 4 << 30}
        cards = (pipeline.cards([torrent], {}, now, set())
                 + pipeline.store_cards({key: prog}, now, {7})
                 + [pipeline.waiting_card('gog:1000003', 'Quiet Harbour', 'quiet-harbour')])
        job = nx.Job([*nx.CLI, '--store-install', 'gog:1000002', '--yes'], "Installing SB",
                     'sample-bento', 'install', 'Sample Bento')
        job.state = 'running'
        queued = nx.Job([*nx.CLI, '--store-install', 'gog:1000003', '--yes'], "Installing QH",
                        'quiet-harbour', 'install', 'Quiet Harbour')
        other = nx.Job([*nx.CLI, '--store-install', 'gog:1000004', '--yes'], "Installing X",
                       'x', 'install', 'X')
        other.state = 'running'
        rows = nx.theatre_rows([torrent], [job, queued, other], [], {}, now, mono, cards=cards)
        by = {r['key']: r for r in rows}
        self.assertEqual(set(by), {'torrent:dl', 'store:gog:1000002', 'store:gog:1000003',
                                   f'job:{id(other)}'})
        sb = by['store:gog:1000002']
        self.assertEqual((sb['kind'], sb['group'], sb['primary'], sb['title']),
                         ('card', 'progress', 'stop', 'Sample Bento'))
        self.assertEqual([t['stage'] for t in sb['track']], ['download', 'prepare', 'finish'])
        self.assertEqual(by['store:gog:1000003']['group'], 'queue')

    def test_store_card_buttons(self):
        from nexus import pipeline
        from nexus.gui.pipeline_view import buttons
        from nexus.gui.downloads import PRIMARY_LABELS, _card_row
        base = pipeline.waiting_card('gog:1', 'T', 't')

        def card(state, reason=None):
            return {**base, 'state': state, 'reason': reason}
        for st in ('downloading', 'installing', 'finishing', 'waiting'):
            self.assertEqual(buttons(card(st)), [('stop', "Stop", False)], st)
        self.assertEqual(buttons(card('failed', 'error'), has_log=True),
                         [('retry', "Resume", True), ('log', "Show log", False)])
        self.assertEqual(buttons(card('failed', 'cancelled')), [('retry', "Resume", True)])
        self.assertEqual(buttons(card('failed', 'disk')),
                         [('room', "Make room…", True), ('retry', "Resume", False)])
        self.assertEqual(buttons(card('ready')), [('play', "Play", True), ('show', "Show", False)])
        self.assertEqual(_card_row(card('downloading'), {})[:2], ('progress', 'stop'))
        self.assertEqual(_card_row(card('failed', 'stopped'), {})[:2], ('progress', 'retry'))
        self.assertEqual(_card_row(card('waiting'), {})[:2], ('queue', 'stop'))
        self.assertEqual(PRIMARY_LABELS['stop'], "Stop")
        from nexus.gui.downloads import row_label
        self.assertEqual(row_label({'kind': 'card', 'primary': 'retry',
                                    'ref': card('failed', 'error')}), "Resume")
        self.assertEqual(row_label({'kind': 'card', 'primary': 'retry',
                                    'ref': {'hash': 'h', 'state': 'failed'}}), "Retry")
        self.assertEqual(row_label({'kind': 'job', 'primary': None, 'ref': None}), "Options")
        rows = nx.theatre_rows([], [], [], {}, 1e9, 1.0, cards=[card('failed', 'error')])
        self.assertEqual(rows[0]['label'], "Resume")
        # a torrent's own buttons are as they were
        t = {'state': 'failed', 'reason': 'error', 'hash': 'h'}
        self.assertEqual(buttons(t)[1], ('verify', "Verify & retry", False))

    def test_a_played_ready_card_leaves_theatre_downloads(self):
        import time as _t
        from nexus import pipeline
        now = _t.time()
        raw = [{'hash': 'rdy', 'name': 'Rdy', 'title': 'Rdy', 'slug': 'rdy', 'tracked': True,
                'done': True, 'percent': 100.0, 'installed': True,
                'installed_at': _iso_ago(now, 600)}]
        cards = pipeline.cards(raw, {}, now, set())
        played = [{'slug': 'rdy', 'display_name': 'Rdy', 'last_played': _iso_ago(now, 60)}]
        fresh = [{'slug': 'rdy', 'display_name': 'Rdy', 'last_played': _iso_ago(now, 6000)}]
        self.assertEqual(nx.theatre_rows(raw, [], played, {}, now, 1.0, cards=cards), [])
        rows = nx.theatre_rows(raw, [], fresh, {}, now, 1.0, cards=cards)
        self.assertEqual([r['key'] for r in rows], ['torrent:rdy'])

    def test_theatre_rows_without_cards_have_no_track(self):
        rows = nx.theatre_rows([{'hash': 'h', 'name': 'N', 'tracked': True, 'percent': 5}],
                               [], [], {}, 1e9, 1.0)
        self.assertEqual(rows[0]['kind'], 'torrent')
        self.assertNotIn('track', rows[0])

    def test_fmt_duration(self):
        f = nx.fmt_duration
        self.assertEqual([f(0), f(42), f(60), f(61), f(120), f(125.4)],
                         ["0 min", "42 min", "1 h", "1 h 1 min", "2 h", "2 h 5 min"])

    def test_session_unlocks(self):
        t0 = datetime(2026, 10, 30, 20, 0, 0)
        ts = t0.timestamp()
        items = [{'unlocked': True, 'time': ts + 10, 'title': 'a'},
                 {'unlocked': True, 'time': ts - 59, 'title': 'slack'},
                 {'unlocked': True, 'time': ts - 61, 'title': 'before'},
                 {'unlocked': True, 'time': 0, 'title': 'no time'},
                 {'unlocked': False, 'time': ts + 5, 'title': 'locked'},
                 {'unlocked': True, 'time': ts + 99, 'title': 'last'}]
        self.assertEqual([a['title'] for a in nx.session_unlocks(items, t0)],
                         ['last', 'a', 'slack'])
        self.assertEqual(nx.session_unlocks(None, t0), [])

    def test_featured_games_order(self):
        games = fake_games()
        games[2]['playing'] = True
        out = [g['slug'] for g in nx.featured_games(games)]
        self.assertEqual(out[0], 'gamma')                      # playing first
        self.assertEqual(out[1:3], ['alpha', 'steam-1'])       # then most recent
        self.assertEqual(len(out), len(set(out)))


@unittest.skipIf(nx is None, "PyQt6 not available")
class Collections(unittest.TestCase):
    def test_prefs_round_trip_and_rules(self):
        import tempfile
        from pathlib import Path
        from unittest import mock
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(nx.LibraryPrefs, 'PATH', Path(d) / 'library.json'):
            p = nx.LibraryPrefs()
            self.assertEqual(p.add_collection('  Couch   co-op '), 'Couch co-op')
            self.assertEqual(p.add_collection('couch CO-OP'), 'Couch co-op')   # same one
            self.assertIsNone(p.add_collection('   '))
            self.assertTrue(p.toggle_member('Couch co-op', 'alpha'))
            p.add_collection('Short')
            self.assertIsNone(p.rename_collection('Short', 'couch co-op'))     # taken
            self.assertEqual(p.rename_collection('Short', 'Quick'), 'Quick')
            q = nx.LibraryPrefs()
            self.assertEqual(list(q.collections), ['Couch co-op', 'Quick'])     # order kept
            self.assertEqual(q.collections_of('alpha'), ['Couch co-op'])
            self.assertFalse(q.toggle_member('Couch co-op', 'alpha'))
            q.delete_collection('Quick')
            self.assertEqual(list(nx.LibraryPrefs().collections), ['Couch co-op'])

    def test_actions_offer_every_collection(self):
        saved = list(nx.COLLECTION_NAMES)
        nx.COLLECTION_NAMES[:] = ['Couch', 'Short']
        try:
            g = {'slug': 'a', 'source': 'nexus', 'launcher': '/a', 'collections': ['Short']}
            acts = {a.key: a for a in nx.game_actions(g)}
            self.assertFalse(acts['col:Couch'].checked)
            self.assertTrue(acts['col:Short'].checked)
            self.assertIn('col-new', acts)
            owned = {'slug': 's', 'source': 'steam', 'appid': 1, 'installed': False}
            keys = [a.key for a in nx.game_actions(owned)]
            self.assertIn('col:Couch', keys)                  # not installed: still sortable
            self.assertIn('col:Couch', [a.key for a in nx.game_actions(g, theatre=True)])
        finally:
            nx.COLLECTION_NAMES[:] = saved

    def test_dashboard_gets_the_new_widgets_in_place(self):
        old = [{'id': k, 'size': d, 'hidden': h} for k, _s, d, h in nx.DASH_KINDS
               if k not in ('pick', 'collections')]
        ids = [it['id'] for it in nx.dash_normalize(old)]
        self.assertEqual(ids[ids.index('stage') + 1], 'pick')
        self.assertEqual(ids[ids.index('favourites') + 1], 'collections')
        self.assertEqual([i for i in ids if i not in ('pick', 'collections')],
                         [it['id'] for it in old])


@unittest.skipIf(nx is None, "PyQt6 not available")
class Surprise(unittest.TestCase):
    class Rng:
        def __init__(self):
            self.seen = None

        def choices(self, pop, weights):
            self.seen = dict(zip([g['slug'] for g in pop], weights))
            return [pop[weights.index(max(weights))]]

    def games(self):
        return [{'slug': 'fresh', 'launcher': '/f'},
                {'slug': 'old', 'launcher': '/o', 'last_played': '2026-01-01T10:00:00'},
                {'slug': 'recent', 'launcher': '/r', 'last_played': '2026-10-10T10:00:00',
                 'favorite': True},
                {'slug': 'hidden', 'launcher': '/h', 'hidden': True},
                {'slug': 'playing', 'launcher': '/p', 'playing': True},
                {'slug': 'owned', 'source': 'steam', 'installed': False}]

    def test_only_playable_games_weighted(self):
        from datetime import datetime
        rng = self.Rng()
        g = nx.surprise_pick(self.games(), rng, now=datetime(2026, 10, 14))
        self.assertEqual(rng.seen, {'fresh': 3.0, 'old': 2.0, 'recent': 1.5})
        self.assertEqual(g['slug'], 'fresh')

    def test_recent_picks_are_skipped_while_others_remain(self):
        import random
        rng = random.Random(1)
        for _ in range(30):
            g = nx.surprise_pick(self.games(), rng, recent=('fresh', 'old'))
            self.assertEqual(g['slug'], 'recent')
        g = nx.surprise_pick(self.games()[:1], rng, recent=('fresh',))
        self.assertEqual(g['slug'], 'fresh')             # nothing else: repeat it
        self.assertIsNone(nx.surprise_pick(self.games()[3:], rng))


@unittest.skipIf(nx is None, "PyQt6 not available")
class Search(unittest.TestCase):
    def test_ranking(self):
        games = [{'slug': 'a', 'display_name': 'The Witcher 3: Wild Hunt'},
                 {'slug': 'b', 'display_name': 'Witchfire', 'playtime_minutes': 5},
                 {'slug': 'c', 'display_name': 'Mystery Witch', 'installed': False},
                 {'slug': 'd', 'display_name': 'Hades'}]
        self.assertEqual([g['slug'] for g in nx.search_games(games, 'witch')],
                         ['b', 'a', 'c'])          # starts with, then a word, owned last
        self.assertEqual([g['slug'] for g in nx.search_games(games, 'wild witcher')], ['a'])
        self.assertEqual([g['slug'] for g in nx.search_games(games, "witcher 3: ")], ['a'])
        self.assertEqual(nx.search_games(games, '   '), [])


@unittest.skipIf(nx is None, "PyQt6 not available")
class Actions(unittest.TestCase):
    @linux_features
    def test_theatre_drops_desktop_only_actions(self):
        g = {'slug': 'a', 'source': 'nexus', 'launcher': '/a', 'steam': True}
        desk = [a.key for a in nx.game_actions(g)]
        couch = [a.key for a in nx.game_actions(g, theatre=True)]
        self.assertIn('open-folder', desk)
        self.assertIn('tool:winecfg', desk)
        self.assertIn('remove-steam', desk)                    # checked toggle flips
        self.assertFalse([k for k in couch if k.startswith(('open-folder', 'tool:'))])
        self.assertIn('uninstall', couch)
        self.assertLessEqual({'backup-saves', 'set-proton'}, set(desk))        # w-194
        self.assertFalse({'backup-saves', 'set-proton'} & set(couch))

    @linux_features
    def test_backup_and_proton_in_maintenance(self):
        g = {'slug': 'a', 'source': 'nexus', 'launcher': '/a'}
        acts = {a.key: a for a in nx.game_actions(g)}
        for key, label in (('backup-saves', "Back up saves now"),
                           ('set-proton', "Proton version…")):
            self.assertEqual(acts[key].label, label)
            self.assertEqual(acts[key].sub, "Maintenance")
            self.assertTrue(acts[key].enabled)
        self.assertEqual(nx.action_glyph(acts['backup-saves']), nx.G['save'])
        playing = {a.key: a.enabled for a in nx.game_actions({**g, 'playing': True})}
        self.assertFalse(playing['backup-saves'])
        self.assertTrue(playing['set-proton'])
        busy = {a.key: a.enabled for a in nx.game_actions({**g, 'busy': True})}
        self.assertFalse(busy['backup-saves'])
        self.assertFalse(busy['set-proton'])
        s = {'slug': 'steam-1', 'source': 'steam', 'appid': 1, 'launcher': 'steam://x',
             'installed': True}
        steam = {a.key: a for a in nx.game_actions(s)}
        self.assertNotIn('set-proton', steam)                   # Steam's own Proton choice
        for key, label in (('backup-saves', "Back up saves now"),      # w-248: through its compatdata
                           ('restore-saves', "Restore save backup")):
            self.assertEqual((steam[key].label, steam[key].sub), (label, "Maintenance"))
        for key in ('backup-saves', 'restore-saves'):
            self.assertFalse({a.key: a.enabled for a in nx.game_actions(
                {**s, 'playing': True})}[key])
        couch = [a.key for a in nx.game_actions(s, theatre=True)]
        self.assertNotIn('backup-saves', couch)
        owned = [a.key for a in nx.game_actions({**s, 'installed': False})]
        self.assertFalse({'backup-saves', 'restore-saves'} & set(owned))   # nothing on disk yet

    def test_menu_renders_every_action(self):
        g = {'slug': 's', 'source': 'steam', 'appid': 1, 'launcher': 'steam://x',
             'favorite': True}
        m = nx.build_game_menu(None, g, lambda *a: None)

        def leaves(menu):          # submenus (e.g. Collections) hold their own items
            for a in menu.actions():
                if a.menu() is not None:
                    yield from leaves(a.menu())
                elif not a.isSeparator():
                    yield a
        items = list(leaves(m))
        self.assertEqual(len(items), len(nx.game_actions(g)))
        fav = next(a for a in items if a.text() == "Favourite")
        self.assertTrue(fav.isChecked())
        m.deleteLater()

    def test_stage_pin_actions(self):
        """w-90: the Stage's ⋮ alone offers Pin to Stage / Unpin from Stage,
        in a section of its own right after Play and Open folder."""
        g = {'slug': 's', 'source': 'steam', 'appid': 1, 'launcher': 'steam://x'}
        plain = [a.key for a in nx.game_actions(g)]
        self.assertFalse([k for k in plain if k.startswith('stage-')])
        for stage, key, text, glyph in (('pin', 'stage-pin', "Pin to Stage", 'pin'),
                                        ('unpin', 'stage-unpin', "Unpin from Stage", 'pin_off')):
            acts = nx.game_actions(g, stage=stage)
            keys = [a.key for a in acts]
            self.assertEqual(len(keys), len(plain) + 1)
            at = keys.index(key)
            self.assertEqual(acts[at].label, text)
            self.assertEqual(acts[at].section, 'stage')
            self.assertTrue(all(a.section == 'play' for a in acts[:at]))
            self.assertNotEqual(acts[at + 1].section, 'play')
            self.assertEqual(nx.action_glyph(acts[at]), nx.G[glyph])
            m = nx.build_game_menu(None, g, lambda *a: None, stage=stage)
            texts = [a.text() for a in m.actions()]
            i = texts.index(text)
            self.assertTrue(m.actions()[i - 1].isSeparator())         # its own section
            self.assertTrue(m.actions()[i + 1].isSeparator())
            m.deleteLater()
        self.assertEqual([a.key for a in nx.game_actions(g, theatre=True, stage='pin')],
                         [a.key for a in nx.game_actions(g, theatre=True)])   # never in Theatre
        self.assertEqual([a.key for a in nx.game_actions(g, stage='other')], plain)

    @linux_features                                        # snapshots need btrfs
    def test_move_and_snapshots_only_for_games_nexus_owns(self):
        g = {'slug': 'a', 'source': 'nexus', 'launcher': '/a'}
        self.assertNotIn('move', [a.key for a in nx.game_actions(g)])
        g['owned_dir'] = True
        keys = [a.key for a in nx.game_actions(g)]
        self.assertIn('move', keys)
        self.assertIn('snapshots', keys)
        busy = {a.key: a.enabled for a in nx.game_actions({**g, 'playing': True})}
        self.assertFalse(busy['move'])


@unittest.skipIf(nx is None, "PyQt6 not available")
class Palette(unittest.TestCase):
    def test_fuzzy_score_orders_sensibly(self):
        f = nx.fuzzy_score
        self.assertIsNone(f("xyz", "Hades"))
        self.assertGreater(f("had", "Hades"), f("had", "Hollow Adventure Drift"))
        self.assertIsNotNone(f("hk", "Hollow Knight"))         # word starts
        self.assertIsNone(f("hk", "Shark"))                    # not mid-word scatter
        self.assertIsNotNone(f("ark", "Shark"))                # but a substring is fine
        self.assertIsNotNone(f("hdes", "Hades"))
        self.assertGreater(f("app", "Appearance"), f("app", "Wrapped"))

    def test_rank_two_words_and_recent(self):
        E = nx.Entry
        es = [E('command', "Move to another drive…", key='a', keywords="move"),
              E('game', "Nocturne", key='game:noc'), E('game', "Hades", key='game:hades'),
              E('command', "Disabled thing", key='x', enabled=False)]
        self.assertEqual(nx.rank(es, "noc")[0].key, 'game:noc')
        self.assertEqual([e.key for e in nx.rank(es, "", recent=['game:hades'])][:1],
                         ['game:hades'])
        self.assertEqual(nx.rank(es, "zzz"), [])


@unittest.skipIf(nx is None, "PyQt6 not available")
class Window(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._saved = (nx.cli_json, nx.LibraryPrefs.save, nx.CliQuery)
        set_gui('cli_json', lambda *a, **k: None)
        nx.LibraryPrefs.save = lambda self: None
        set_gui('CliQuery', lambda *a, **k: None)

    @classmethod
    def tearDownClass(cls):
        set_gui('cli_json', cls._saved[0])
        nx.LibraryPrefs.save = cls._saved[1]
        set_gui('CliQuery', cls._saved[2])

    def setUp(self):
        # The real machine's power rows would change every quick-menu list,
        # and power() must never run for real.
        for name, ret in (('power_caps', set()), ('power', True), ('bluetooth_pads', []),
                          ('bluetooth_disconnect', True)):
            p = mock.patch(f'nexus.platform.{name}', return_value=ret)
            setattr(self, name, p.start())
            self.addCleanup(p.stop)
        # The window polls /proc 800 ms after it is built; on a slow machine
        # that answer (nothing running) lands mid-test and ends a game the
        # test just marked as running. Tests that need a poll call it.
        p = mock.patch.object(nx.MainWindow, '_poll_running', lambda self: None)
        p.start()
        self.addCleanup(p.stop)
        self.win = nx.MainWindow()
        self.win.resize(1300, 850)
        self.win.prefs.close_to_tray_set = True      # closing must not ask (w-106)
        self.win.show()
        self.win._on_library({'games': fake_games(), 'disks': []}, '')
        QApplication.processEvents()

    def tearDown(self):
        from PyQt6.QtCore import QEvent
        # A job or CLI query a failed test left running: kill it first, or it
        # calls back into this window after it's gone.
        stop_leftovers(self.win.jobs)
        self.win.close()
        self.win.deleteLater()
        QApplication.processEvents()
        # processEvents() never runs deleteLater outside an event loop: every
        # test's window used to stay alive, and each restyle repolished them all.
        QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)

    def test_collections_chips_filter_rename_delete(self):
        w = self.win
        w.prefs.collections = {}
        w._create_collection('Couch', 'alpha')
        self.assertEqual(w.game('alpha')['collections'], ['Couch'])
        w.go(w.LIBRARY)
        self.facet('yours', 'col:Couch').click()
        self.assertEqual([g['slug'] for g in w._shown_games], ['alpha'])
        w.on_game_action('col:Couch', w.game('gamma'))
        self.assertEqual(sorted(g['slug'] for g in w._shown_games), ['alpha', 'gamma'])
        w._rename_collection('Couch', 'Sofa')
        self.assertEqual(w._facets, {'yours': ['col:Sofa']})
        self.assertTrue(self.facet('yours', 'col:Sofa').isChecked())
        self.assertIsNone(self.facet('yours', 'col:Couch'))
        w._delete_collection('Sofa')
        self.assertEqual(w._facets, {})                        # its value is gone
        self.assertEqual(w.game('alpha')['collections'], [])
        self.assertEqual(nx.COLLECTION_NAMES, [])

    def facet(self, group, value):
        """The value's chip in the Library's Filter panel, counted afresh."""
        self.win.go(self.win.LIBRARY)
        self.win._feed_filter()
        return self.win.facet_panel.chip(group, value)

    def test_store_values(self):
        w = self.win
        self.assertIsNone(self.facet('store', 'epic'))         # no Epic games yet
        epic = {'slug': 'epic-Kiwi', 'display_name': 'Kiwi', 'source': 'epic',
                'installed': True, 'launcher': 'com.epicgames.launcher://apps/x'}
        dup = {'slug': 'epic-Beta', 'display_name': 'Beta', 'source': 'epic', 'installed': True}
        w._on_library({'games': fake_games() + [epic, dup], 'disks': []}, '')
        w.go(w.LIBRARY)
        self.facet('store', 'epic').click()
        # Beta is on Steam too: one tile, the Steam one.
        self.assertEqual([g['slug'] for g in w._shown_games], ['epic-Kiwi'])
        self.assertEqual(w.game('epic-Beta')['dup_of'], 'steam-1')
        self.assertEqual(w.game('steam-1')['dup_also'], ['epic'])
        w._on_library({'games': fake_games(), 'disks': []}, '')
        self.assertIsNotNone(self.facet('store', 'epic'))      # still in use
        w.set_filter({})
        self.assertIsNone(self.facet('store', 'epic'))

    def test_gog_sign_out_reloads_the_library(self):
        w = self.win
        with mock.patch.object(w, 'reload_library') as reload:
            w.settings.library_stale.emit()
        reload.assert_called_once_with()

    def test_store_sync_jobs_refresh_their_own_row(self):
        """w-228: a finished --store-sync gog refreshes GOG's row only; --store-sync epic,
        Epic's only. Each through its own account's status call."""
        w = self.win
        w.settings.load()
        for argv, who, other in ((['--store-sync', 'gog'], 'gog', 'epic'),
                                 (['--store-sync', 'epic'], 'epic', 'gog')):
            job = nx.Job([*nx.CLI, *argv], "Reading games", None, 'task')
            job.state = 'done'
            with mock.patch.object(w.settings.stores[who], 'status') as mine, \
                    mock.patch.object(w.settings.stores[other], 'status') as theirs:
                w._job_done(job)
            mine.assert_called_once_with()
            theirs.assert_not_called()
        job = nx.Job([*nx.CLI, '--store-sync', 'nonesuch'], "Reading games", None, 'task')
        job.state = 'done'
        w._job_done(job)                                # an unknown store: ignored

    def test_epic_sync_adopted_toast(self):
        """w-233: a --store-sync that adopted games from Heroic says so once;
        one that adopted none says nothing more than 'done'."""
        w = self.win
        w.settings.load()
        for events, count in (({'adopted': {'store': 'epic', 'count': 2}}, 1),
                              ({'adopted': {'store': 'epic', 'count': 1, 'by': 'egl'}}, 1), ({}, 0)):
            job = nx.Job([*nx.CLI, '--store-sync', 'epic'], "Reading games", None, 'task')
            job.state, job.events = 'done', events
            toasts = []
            with mock.patch.object(w, 'toast', lambda text, *a, **k: toasts.append(text)), \
                    mock.patch.object(w.settings.stores['epic'], 'status'):
                w._job_done(job)
            said = [t for t in toasts if 'Adopted' in t]
            self.assertEqual(len(said), count, toasts)
            if count:
                self.assertEqual(said[0], (
                    "Adopted 2 Epic games from Heroic; Heroic keeps their files and updates"
                    if events['adopted']['count'] == 2 else
                    "Adopted 1 Epic game from Epic Games Launcher; Epic Games Launcher keeps "
                    "its files and updates"))

    def test_gog_value_only_with_a_gog_game(self):
        w = self.win
        self.assertIsNone(self.facet('store', 'gog'))
        gog = {'slug': 'gog-1000001', 'display_name': 'Sample Lantern', 'source': 'gog',
               'installed': True, 'exe': '/games/lantern/Lantern.exe'}
        w._on_library({'games': fake_games() + [gog], 'disks': []}, '')
        w.go(w.LIBRARY)
        self.facet('store', 'gog').click()
        self.assertEqual([g['slug'] for g in w._shown_games], ['gog-1000001'])
        w.set_filter({})

    def test_surprise_opens_a_game_page(self):
        w = self.win
        w.go(w.LIBRARY)
        w.surprise()
        self.assertEqual(len(w.selected), 1)
        self.assertTrue(w.details.isVisible())
        self.assertIn(w.selected[0], ('alpha', 'steam-1', 'gamma'))

    @linux_only                     # sh + SIGTERM; Windows cancelling is phase 4
    def test_quit_waits_for_running_jobs(self):
        import time
        from PyQt6.QtGui import QCloseEvent
        # Exits 0.3 s after SIGTERM, like a CLI stopping wine cleanly.
        job = nx.Job(['sh', '-c', 'trap "sleep 0.3; exit 0" TERM; '
                      'while :; do sleep 0.05; done'], "Fake install", 'alpha', 'install')
        self.win.jobs.submit(job)
        self.assertTrue(job.proc.waitForStarted(3000))
        ev = QCloseEvent()
        self.win.closeEvent(ev)
        self.assertFalse(ev.isAccepted())                      # asks first
        self.assertTrue(self.win.modal.isVisible())
        self.win.modal.cancel()
        self.win.quit_after_jobs()
        self.assertEqual(job.state, 'cancelling')
        self.assertTrue(self.win.isVisible())                  # still there meanwhile
        end = time.monotonic() + 5
        while self.win.isVisible() and time.monotonic() < end:
            QApplication.processEvents()
            time.sleep(0.02)
        self.assertEqual(job.state, 'cancelled')
        self.assertFalse(self.win.isVisible())

    def test_play_transitions_call_cli_only_when_opted_in_or_pending(self):
        from nexus import slowplay
        w = self.win
        calls = []
        pending = {'v': False}
        with patch_gui('cli_json', lambda args, cb, *a, **k: calls.append(args)), \
                mock.patch.object(slowplay, 'pending', lambda: pending['v']):
            w.config = dict(w.config, slow_while_playing=False)
            w._apply_running({'alpha'})
            w._apply_running(set())
            self.assertEqual(calls, [])                          # off by default: no call at all
            w.config = dict(w.config, slow_while_playing=True)
            w._apply_running({'alpha'})
            w._apply_running({'alpha', 'gamma'})                 # still playing: no flip
            w._apply_running(set())
            self.assertEqual(calls, [['--torrent-while-playing', 'start', '--json'],
                                     ['--torrent-while-playing', 'end', '--json']])
            del calls[:]
            w.config = dict(w.config, slow_while_playing=False)  # switched off mid-game
            pending['v'] = True                                  # but a slowdown is in place
            w._apply_running({'alpha'})
            w._apply_running(set())
            self.assertEqual([c[1] for c in calls], ['start', 'end'])

    def test_hidden_window_still_polls_for_the_slowdown(self):
        from nexus import slowplay
        w = self.win
        polled, calls = [], []
        w._playing = set()
        w.hide()
        with mock.patch.object(nx.MainWindow, '_poll_running', nx.PlayMixin._poll_running), \
                patch_gui('in_thread', lambda fn, cb: polled.append(fn)), \
                patch_gui('cli_json', lambda args, cb, *a, **k: calls.append(args[1])), \
                mock.patch.object(slowplay, 'pending', lambda: False):
            w.config = dict(w.config, slow_while_playing=False)
            w._poll_running()
            self.assertEqual(polled, [])                      # hidden, nothing to watch
            w.config = dict(w.config, slow_while_playing=True)
            w._poll_running()
            self.assertEqual(len(polled), 1)                  # option on: it looks
            w._running_query = False
            w._on_running({'alpha'}, None)                    # a game appears
            w._on_running(set(), None)                        # and goes
            self.assertEqual(calls, ['start', 'end'])

    def test_startup_syncs_a_leftover_state(self):
        from nexus import slowplay
        w = self.win
        calls = []
        with patch_gui('cli_json', lambda args, cb, *a, **k: calls.append(args)), \
                mock.patch.object(slowplay, 'pending', lambda: False):
            w._slow_startup()
            self.assertEqual(calls, [])
        with patch_gui('cli_json', lambda args, cb, *a, **k: calls.append(args)), \
                mock.patch.object(slowplay, 'pending', lambda: True):
            w._slow_startup()
        self.assertEqual(calls, [['--torrent-while-playing', 'sync', '--json']])

    def test_quit_restores_without_agent(self):
        from PyQt6.QtGui import QCloseEvent
        from nexus import instance, slowplay
        w = self.win
        for pending, agent, want in ((True, False, 1), (True, True, 0), (False, False, 0)):
            spawned = []
            with mock.patch.object(slowplay, 'pending', lambda p=pending: p), \
                    mock.patch.object(instance, 'agent_running', lambda a=agent: a), \
                    mock.patch('nexus.platform.spawn_detached',
                                      lambda cmd, **k: spawned.append(cmd)):
                ev = QCloseEvent()
                w.closeEvent(ev)
                self.assertTrue(ev.isAccepted())
            self.assertEqual(len(spawned), want, (pending, agent))
            if want:
                self.assertEqual(spawned[0][-2:], ['--torrent-while-playing', 'end'])

    def test_first_paint_from_the_cached_library(self):
        import json
        import tempfile
        from pathlib import Path
        from unittest import mock
        with tempfile.TemporaryDirectory() as d:
            cache = Path(d) / 'library.json'
            args = self.win._library_args()
            cache.write_text(json.dumps({'args': args,
                                         'data': {'games': fake_games(), 'disks': []}}))
            with mock.patch.object(nx.MainWindow, 'LIB_CACHE', cache):
                win = nx.MainWindow()
                try:
                    self.assertEqual(len(win._games), 3)              # before the CLI answers
                    alpha = win.game('alpha')
                    self.assertTrue(alpha['stale'])
                    self.assertFalse(nx.play_enabled(alpha))          # not until confirmed
                    fresh = fake_games()[:2]
                    win._on_library({'games': fresh, 'disks': []}, '')
                    self.assertFalse(win.game('alpha')['stale'])
                    self.assertTrue(nx.play_enabled(win.game('alpha')))
                    saved = json.loads(cache.read_text())
                    self.assertEqual(len(saved['data']['games']), 2)  # the new scan is kept
                finally:
                    drop(win)

    def test_pad_opens_deal_links_in_the_sheet(self):
        card = nx.DealCard({'title': 'Deal Game', 'appid': 10, 'links': {}}, 'deals', None,
                           set())
        card.links = [("Open in Steam", 'steam://store/10'),
                      ("Open on Game-db", 'https://gamedb.example/g/10')]
        self.win.dealspage.layout().addWidget(card)
        self.win.go(self.win.DEALS)
        self.win.input.set('pad')
        card._menu(card.mapToGlobal(card.rect().center()))
        self.assertTrue(self.win.sheet.isVisible())
        rows = [b.text() for b in self.win.sheet.findChildren(QPushButton)]
        self.assertEqual(rows, ["Open in Steam", "Open on Game-db", "Copy link"])
        self.win.sheet.close_sheet()

    def test_pad_opens_the_spotlight_options_in_the_sheet(self):
        spot = nx.DealSpotlight()
        self.win.dealspage.layout().addWidget(spot)
        spot.set_items([{'appid': 10, 'title': 'Deal Game',
                         'steamUrl': 'https://store.steampowered.com/app/10/',
                         'price': {'best': {'url': 'https://shop.example/10', 'shop': 'Shop'},
                                   'ggUrl': 'https://gg.deals/game/10/'}},
                        {'appid': 11, 'title': 'Other'}],
                       {'10': {'slug': 'deal-game', 'title': 'Deal Game'}}, None)
        self.win.go(self.win.DEALS)
        self.win.input.set('pad')
        got = []
        spot.activated.connect(got.append)
        spot.setFocus()
        # X on a pad arrives as the Menu key. Straight to the widget: a sent
        # key event would flip the input mode to 'keyboard' (and a QMenu).
        from PyQt6.QtGui import QKeyEvent
        spot.keyPressEvent(QKeyEvent(QKeyEvent.Type.KeyPress, Qt.Key.Key_Menu,
                                     Qt.KeyboardModifier.NoModifier))
        self.assertTrue(self.win.sheet.isVisible())
        rows = [b for b in self.win.sheet.findChildren(QPushButton)]
        self.assertEqual([b.text() for b in rows],
                         ["Open deal", "Grab from FitGirl", "Steam page", "Compare on GG.deals",
                          "Next deal", "Previous deal"])
        rows[3].click()                         # runs once the sheet has closed
        self.assertFalse(self.win.sheet.isVisible())
        self.assertEqual(got, ['https://gg.deals/game/10/'])

    WISH = {'configured': True, 'url': None, 'summary': {'wishlist': [
        {'appid': 10, 'title': 'Hollow Knight: Silksong', 'price': {'onSale': True,
                                                                     'currentStr': '9 €'}},
        {'appid': 11, 'title': 'Elden Ring', 'price': {'onSale': True, 'currentStr': '20 €'}},
        {'appid': 12, 'title': 'No Repack', 'price': {'onSale': True, 'currentStr': '1 €'}}]},
        'repacks': {'10': {'slug': 'hollow-knight-silksong', 'title': 'Hollow Knight: Silksong',
                           'url': 'https://fitgirl-repacks.site/hollow-knight-silksong/',
                           'confidence': 'exact'},
                    '11': {'slug': 'elden-ring', 'title': 'ELDEN RING: Deluxe Edition',
                           'url': 'https://fitgirl-repacks.site/elden-ring/',
                           'confidence': 'close'}}}

    def _deals(self):
        d = self.win.dealspage
        d.set_gamedb(True)                # these are the Game-db sections
        # Not the state the real app left in library.json.
        d._section, d._view, d._filter, d._sort, d._hide_owned, d._query = (
            'deals', 'grid', 'sale', 'best', False, '')
        d.owned_chip.blockSignals(True)
        d.owned_chip.setChecked(False)
        d.owned_chip.blockSignals(False)
        d.res = json.loads(json.dumps(self.WISH))
        d._loaded = True
        d._render()
        return d

    def test_failed_deals_refresh_keeps_what_is_shown(self):
        d = self._deals()
        d._busy = False
        with patch_gui('cli_json', lambda args, cb, *a, **k: cb(None, 'timed out')):
            d.refresh(force=True)
        self.assertEqual(len(d._cards), 3)
        self.assertTrue(d.banner.isVisibleTo(d))
        self.assertIn('timed out', d.banner.text())
        self.assertEqual(d.error, '')                     # there is something to show

    def test_deals_search_reuses_cards(self):
        d = self._deals()
        before = {c.item['appid']: c for c in d._cards}
        for c in before.values():
            c._marker = True
        d._query = 'elden'
        d._fill()
        self.assertEqual([c.item['appid'] for c in d._cards], [11])
        self.assertIs(d._cards[0], before[11])
        d._query = ''
        d._fill()
        self.assertEqual(sorted(c.item['appid'] for c in d._cards), [10, 11, 12])
        self.assertTrue(all(getattr(c, '_marker', False) for c in d._cards))
        self.assertTrue(all(c.isVisibleTo(d) for c in d._cards))   # pooled ones re-shown
        d.res = json.loads(json.dumps(self.WISH))                  # new data: new cards
        d._render()
        self.assertFalse(any(getattr(c, '_marker', False) for c in d._cards))

    def test_deal_art_waits_for_the_resize_to_settle(self):
        from PyQt6.QtGui import QPixmap
        art = nx.DealArt(100, 50, 4)
        self.addCleanup(art.deleteLater)
        art._path, art._pm = '/x.png', QPixmap(100, 50)
        asked = []
        with mock.patch.object(nx.ART, 'peek', lambda *a, **k: None), \
                mock.patch.object(nx.ART, 'request', lambda p, w, h, cb, **k: asked.append((w, h))):
            for w in range(102, 140, 2):
                art.resize_to(w, 50)
            self.assertEqual(asked, [])                 # old pixmap, drawn scaled
            self.assertIsNotNone(art._pm)
            art.refresh_size()
            self.assertEqual(asked, [(138, 50)])

    def test_deals_filled_while_hidden_use_every_column_when_shown(self):
        # The warm-up fills Deals before it is ever shown, when the scroll
        # viewport still has its unlaid-out width; opening the page must
        # recount the columns (it used to stay at 1-2 until a tab switch).
        self.win.resize(1600, 900)
        self.win.go(self.win.HOME)
        QApplication.processEvents()
        d = self._deals()
        self.win.go(self.win.DEALS)
        QApplication.processEvents()
        self.assertGreaterEqual(d._columns(), 3)
        self.assertEqual(d._cols, d._columns())
        grid = d._grids[0]
        self.assertEqual({grid.getItemPosition(grid.indexOf(c))[1] for c in grid._cards},
                         set(range(min(3, d._cols))))

    def test_deals_card_cap_says_so(self):
        with mock.patch.object(nx.DealsPage, 'MAX_CARDS', 2):
            d = self._deals()
            self.assertEqual(len(d._cards), 2)
            notes = [lb.text() for lb in d.findChildren(QLabel) if not lb.isHidden()]
            self.assertTrue(any('first 2 of 3' in t for t in notes), notes)

    def test_spotlight_redecodes_after_a_resize_mid_decode(self):
        from PyQt6.QtGui import QPixmap
        sp = nx.DealSpotlight()                 # Theatre-era widget; not on the page (w-146)
        self.addCleanup(sp.deleteLater)
        asked = []
        with mock.patch.object(nx.ART, 'peek', lambda *a, **k: None), \
                mock.patch.object(nx.ART, 'request', lambda p, w, h, cb, **k: asked.append((w, h))):
            sp._path = '/art/x.jpg'
            want = sp._size()
            sp._decoded(('/art/x.jpg', want[0] + 128, want[1]), QPixmap(4, 4))   # old width
            self.assertEqual(asked, [want])
            asked.clear()
            sp._decoded(('/art/x.jpg', *want), QPixmap(4, 4))                    # right one
            self.assertEqual(asked, [])

    def test_spotlight_counter_reads_on_a_light_theme(self):
        from PyQt6.QtGui import QColor, QPixmap
        items = [{'title': f'Deal {i}', 'price': {'currentStr': '1€'}} for i in range(3)]
        try:
            self.win.set_appearance({**nx.APPEARANCE_DEFAULT, 'theme': 'dawn'})
            sp = nx.DealSpotlight()
            self.addCleanup(sp.deleteLater)
            sp.resize(900, sp.H)
            sp.set_items(items, {}, None)
            pm = QPixmap(900, sp.H)
            pm.fill(QColor('#f2ede4'))                 # light art under the counter
            sp._pm = pm
            sp.show()
            QApplication.processEvents()
            g = sp.counter.geometry()
            under = sp.grab().toImage().pixelColor(g.x() + 3, g.center().y())
            self.assertLess(under.lightnessF(), 0.35)  # white "1 / 3" on a dark backing
        finally:
            self.win.set_appearance(dict(nx.APPEARANCE_DEFAULT))

    def test_deals_show_fitgirl_matches_and_filter(self):
        d = self._deals()
        cards = {c.item['appid']: c for c in d._cards}
        self.assertIn("FitGirl", cards[10].art.badges())
        self.assertIn("FitGirl?", cards[11].art.badges())                # a likely match
        self.assertNotIn("FitGirl", cards[12].art.badges())
        self.assertIsNone(cards[12].grab)
        self.assertIsNotNone(cards[10].grab)
        d._pick('_filter', 'fitgirl')
        self.assertEqual(sorted(c.item['appid'] for c in d._cards), [10, 11])
        chips = [b.text() for b in d.sub_host.findChildren(QPushButton)]
        self.assertIn("On FitGirl  2", chips)
        self.assertIn("2 games", d.summary.text())
        # A download for the game shows on its card, in place of Get it (w-193).
        card = next(c for c in d._cards if c.item['appid'] == 10)
        self.assertEqual(card.grab.text(), "Get it")
        d.set_downloads(self._pipeline_data([self._deal_row(percent=42)])['pipeline'])
        self.assertEqual(card.dl.text(), "Downloading 42% · Download done in about 10 min")
        self.assertEqual(card.grab.text(), "Cancel…")         # Cancel on the card itself
        self.assertFalse(card.bar.isHidden())
        d.forget_repack('11')
        self.assertEqual([c.item['appid'] for c in d._cards], [10])

    def test_deals_sort_search_and_owned(self):
        d = self._deals()
        d.res['owned_appids'] = [11]
        wl = d.res['summary']['wishlist']
        wl[0]['price'].update(cutPct=10, current=9)
        wl[1]['price'].update(cutPct=50, current=20, atHistoricalLow=True)
        wl[2]['price'].update(cutPct=30, current=1)
        with mock.patch.object(d, '_save_state'):
            d._render()
            self.assertEqual([c.item['appid'] for c in d._cards], [11, 12, 10])
            d._pick('_sort', 'price')
            self.assertEqual([c.item['appid'] for c in d._cards], [12, 10, 11])
            self.assertIn("Owned", next(c for c in d._cards if c.item['appid'] == 11)
                          .art.badges())
            d.owned_chip.setChecked(True)
            self.assertEqual([c.item['appid'] for c in d._cards], [12, 10])
            d.search.setText("silk")
            d._search_timer.timeout.emit()
            self.assertEqual([c.item['appid'] for c in d._cards], [10])

    def test_deal_price_helpers(self):
        self.assertEqual(nx.deal_was({'current': 10.03, 'cutPct': 44, 'currentStr': '€10.03'}),
                         '€17.91')
        self.assertEqual(nx.deal_was({'current': 9.0, 'cutPct': 25, 'currentStr': '9,00€'}),
                         '12,00€')
        self.assertIsNone(nx.deal_was({'current': 9.0, 'cutPct': 0, 'currentStr': '€9'}))
        self.assertEqual(nx.DealsPage._month({'releaseDate': '2031-03-05T00:00:00.000Z'}),
                         "March 2031")
        self.assertEqual(nx.DealsPage._month({'releaseDate': None}), "Later")

    def test_grab_reads_the_page_then_offers_the_sheet(self):
        d = self._deals()
        calls = []
        page = {'title': 'Hollow Knight: Silksong – v1.0', 'repack_size': 'from 5 GB',
                'original_size': '8 GB', 'size_bytes': 5 << 30, 'magnets': 1,
                'client': 'transmission', 'dest': '/dl', 'free_bytes': 1 << 30}
        with patch_gui('cli_json', lambda a, cb, *_x: (calls.append(a), cb(
                page if a[0] == '--repack-page' else {'hash': 'b' * 40}, None))):
            card = next(c for c in d._cards if c.item['appid'] == 10)
            card.grab.click()
            self.assertEqual(calls[0][:2], ['--repack-page', 'hollow-knight-silksong'])
            self.assertTrue(self.win.sheet.isVisible())
            # An older page (no install keys): the download's drive alone.
            self.assertIn("on /dl (1.1 GB free) · short by 4.3 GB", self.win.sheet.sub.text())
            rows = [b for b in self.win.sheet.findChildren(QPushButton)
                    if b.objectName() == 'SheetRow']
            self.assertEqual(rows[0].text(), "Download — install when it's done")
            self.assertEqual(card.dl.text(), "")          # it asked: no Starting… left behind
            rows[0].click()
            grab = next(a for a in calls if a[0] == '--repack-grab')
            self.assertEqual(grab, ['--repack-grab', 'hollow-knight-silksong', '--appid', '10',
                                    '--json', '--auto-install'])
            self.assertEqual(card.dl.text(), "Starting…")   # until the poll brings its card

    def test_grab_sheet_names_both_drives(self):
        d = self._deals()
        page = {'title': 'Test Game', 'repack_size': '10 GB', 'original_size': '30 GB',
                'size_bytes': 10 * 10**9, 'original_bytes': 30 * 10**9, 'magnets': 1,
                'client': 'transmission', 'dest': '/dl/x', 'free_bytes': 50 * 10**9,
                'dest_drive': '1', 'dest_mount': '/dl', 'install_dest': '/games/x',
                'install_free': 20 * 10**9, 'install_drive': '2', 'install_mount': '/games',
                'committed': {'2': 5 * 10**9}}
        with patch_gui('cli_json', lambda a, cb, *_x, **_k: cb(page, None)):
            card = next(c for c in d._cards if c.item['appid'] == 10)
            card.grab.click()
        sub = self.win.sheet.sub.text()
        self.assertIn("Needs 10.0 GB on /dl (50.0 GB free) and about 30.0 GB on /games "
                      "(20.0 GB free) · short by 15.0 GB", sub)
        self.assertNotIn("repack", sub.split("\n", 1)[1].lower())
        rows = [b for b in self.win.sheet.findChildren(QPushButton)
                if b.objectName() == 'SheetRow']
        self.assertEqual([r.text() for r in rows[:2]],
                         ["Download — install when it's done", "Download only"])
        self.assertTrue(all(r.isEnabled() for r in rows[:2]))       # say it, don't block
        # Same drive, enough room: one "about" line, no shortfall (Get it would
        # start at once now: the sheet is Download only's on a guess, say).
        page.update(install_drive='1', install_mount='/dl', committed={}, free_bytes=500 * 10**9)
        self.win._grab_sheet(card.item, card.repack, page, None)
        self.assertIn("Needs about 40.0 GB on /dl (500.0 GB free)", self.win.sheet.sub.text())
        self.assertNotIn("short by", self.win.sheet.sub.text())

    # ---- w-193: Get it, from a deal to Play ----
    FITS = {'title': 'Hollow Knight: Silksong', 'repack_size': '5 GB', 'original_size': '8 GB',
            'size_bytes': 5 << 30, 'original_bytes': 8 << 30, 'magnets': 1,
            'client': 'transmission', 'dest': '/dl', 'free_bytes': 500 << 30, 'hv': None}

    @staticmethod
    def _deal_row(**kw):
        """A tracked torrent of a Get it, as `--torrents --all` lists it."""
        r = {'hash': 'a' * 40, 'title': 'Hollow Knight: Silksong',
             'slug': 'hollow-knight-silksong', 'appid': '10', 'tracked': True,
             'auto_install': True, 'percent': 42.0, 'done': False, 'state': 'downloading',
             'rate': 1 << 20, 'eta': 600, 'size': 5 << 30, 'original_bytes': 8 << 30}
        r.update(kw)
        return r

    def _cli(self, calls, page):
        def fake(a, cb, *_x, **_k):
            calls.append(a)
            if a[0] == '--repack-page':
                cb(page, None)
            elif a[0] == '--repack-grab':
                cb({'hash': 'a' * 40, 'name': 'x', 'repack_size': '5 GB'}, None)
        return fake

    def test_get_it_starts_at_once_when_it_fits(self):
        d = self._deals()
        calls = []
        card = next(c for c in d._cards if c.item['appid'] == 10)
        with patch_gui('cli_json', self._cli(calls, self.FITS)):
            card.grab.click()
        self.assertEqual([a[0] for a in calls[:2]], ['--repack-page', '--repack-grab'])
        self.assertEqual(calls[1], ['--repack-grab', 'hollow-knight-silksong', '--appid', '10',
                                    '--json', '--auto-install'])
        self.assertFalse(self.win.sheet.isVisible())
        self.assertEqual(card.dl.text(), "Starting…")
        self.assertTrue(d.busy())
        # Download only: the same check, no --auto-install.
        calls.clear()
        with patch_gui('cli_json', self._cli(calls, self.FITS)):
            self.win._deal_repack('get_only', card.item, card.repack)
        self.assertEqual(calls[1][-1], '--json')
        # The grab failed: Starting… goes.
        with patch_gui('cli_json', lambda a, cb, *_x, **_k: cb(
                self.FITS if a[0] == '--repack-page' else {'error': {'message': 'no'}}, None)):
            self.win._deal_repack('get', card.item, card.repack)
        self.assertEqual(card.dl.text(), "")
        self.assertFalse(d.busy())

    def test_get_it_opens_sheet_when_short(self):
        d = self._deals()
        calls = []
        card = next(c for c in d._cards if c.item['appid'] == 10)
        short = {**self.FITS, 'free_bytes': 1 << 30}
        with patch_gui('cli_json', self._cli(calls, short)), \
                mock.patch.object(self.win.room, 'open') as opened:
            card.grab.click()
            self.assertEqual([a[0] for a in calls], ['--repack-page'])     # nothing started
            self.assertTrue(self.win.sheet.isVisible())
            self.assertIn("short by", self.win.sheet.sub.text())
            self.assertIn("Make room for it…", [b.full for b in self.win.sheet.findChildren(
                QPushButton) if b.objectName() == 'SheetRow' and not b.isHidden()])
            next(b for b in self.win.sheet.findChildren(QPushButton)
                 if b.objectName() == 'SheetRow' and b.full == "Make room for it…").click()
            then = opened.call_args[0][1]
            self.assertEqual(then[0], "Get it now")
            then[1]()                                  # room made: Get it reads the page again
        self.assertEqual([a[0] for a in calls], ['--repack-page', '--repack-page'])
        self.assertEqual(card.dl.text(), "")

    def test_get_it_asks_for_a_guess(self):
        d = self._deals()
        calls = []
        card = next(c for c in d._cards if c.item['appid'] == 11)       # 'close': FitGirl?
        with patch_gui('cli_json', self._cli(calls, self.FITS)):
            card.grab.click()
        self.assertEqual([a[0] for a in calls], ['--repack-page'])
        self.assertTrue(self.win.sheet.sub.text().startswith(
            "FitGirl matched this by name — check it's the right game"))
        self.win.sheet.close_sheet()
        # An HV repack asks too, its note first.
        calls.clear()
        card = next(c for c in d._cards if c.item['appid'] == 10)
        with patch_gui('cli_json', self._cli(calls, {**self.FITS, 'hv': 'hv'})):
            card.grab.click()
        self.assertEqual([a[0] for a in calls], ['--repack-page'])
        from nexus import hypervisor
        self.assertTrue(self.win.sheet.sub.text().startswith(hypervisor.note('hv')))
        self.win.sheet.close_sheet()

    def test_deal_card_follows_pipeline_in_place(self):
        d = self._deals()
        card = next(c for c in d._cards if c.item['appid'] == 10)
        ids = [id(c) for c in d._cards]
        now = time.time()
        steps = [
            (self._deal_row(), "Downloading 42% · Download done in about 10 min", "Cancel…"),
            (self._deal_row(state='paused'), "Paused at 42%", "Resume"),
            (self._deal_row(done=True, percent=100.0, auto_install=False, state='seeding'),
             "Downloaded", "Install"),
            (self._deal_row(done=True, percent=100.0, installed=True, slug='hollow',
                            installed_at=datetime.fromtimestamp(now - 60).isoformat()),
             "Ready to play", "Play")]
        for row, text, chip in steps:
            d.set_downloads(self._pipeline_data([row], now)['pipeline'])
            self.assertEqual(card.dl.text(), text)
            self.assertEqual(None if card.grab.isHidden() else card.grab.text(), chip, text)
        self.assertEqual([id(c) for c in d._cards], ids)                 # never rebuilt
        with mock.patch.object(self.win, '_pipeline_action') as act:
            d.set_downloads(self._pipeline_data(
                [steps[-1][0]], now)['pipeline'])
            self.win.downloads.data = self._pipeline_data([steps[-1][0]], now)
            card.grab.click()
        self.assertEqual(act.call_args[0][0], 'play')
        # A day on, the card is gone and the game is in the library.
        d.set_downloads([], {10})
        self.assertEqual((card.dl.text(), card.grab.isHidden()), ("In your library", True))
        d.set_downloads([], set())
        self.assertEqual((card.dl.text(), card.grab.text()), ("", "Get it"))
        # Refused for space: Make room… on the chip.
        started = datetime.fromtimestamp(now - 120).isoformat()
        d.set_downloads(self._pipeline_data([self._deal_row(
            done=True, percent=100.0, install_started=started,
            install_failed=datetime.fromtimestamp(now - 60).isoformat(),
            install_failed_reason='disk')], now)['pipeline'])
        self.assertEqual((card.dl.text(), card.grab.text()),
                         ("Not enough space to install", "Make room…"))

    def test_get_it_again_and_busy_counts_only_deals(self):
        d = self._deals()
        card = next(c for c in d._cards if c.item['appid'] == 10)
        now = time.time()
        ready = self._deal_row(done=True, percent=100.0, installed=True,
                               installed_at=datetime.fromtimestamp(now - 60).isoformat())
        d.set_downloads(self._pipeline_data([ready], now)['pipeline'])
        self.assertEqual(card.dl.text(), "Ready to play")
        # Got again while the old Ready card is still there: Starting… wins.
        d.mark_pending('slug:hollow-knight-silksong', 'b' * 40)
        self.assertEqual(card.dl.text(), "Starting…")
        d.set_downloads(self._pipeline_data([ready], now)['pipeline'])
        self.assertEqual(card.dl.text(), "Starting…")
        new = self._deal_row(hash='b' * 40)
        d.set_downloads(self._pipeline_data([ready, new], now)['pipeline'])
        self.assertEqual(card.dl.text(), "Downloading 42% · Download done in about 10 min")
        self.assertFalse(d._pending)
        self.assertTrue(d.busy())
        # A download no deal shows keeps nothing busy.
        other = self._deal_row(hash='c' * 40, appid='999', slug='other-game')
        d.set_downloads(self._pipeline_data([other], now)['pipeline'])
        self.assertFalse(d.busy())
        # A failed install with a log offers Show log.
        d.has_log = lambda c: True
        started = datetime.fromtimestamp(now - 120).isoformat()
        d.set_downloads(self._pipeline_data([self._deal_row(
            done=True, percent=100.0, install_started=started,
            install_failed=datetime.fromtimestamp(now - 60).isoformat())], now)['pipeline'])
        self.assertIn("Show log", [t for t, _g, _f in card.repack_items()])

    def test_catalogue_row_follows_by_slug(self):
        d = self.win.dealspage
        d.results.set_rows({'rows': [{'slug': 'tin-harbour', 'title': 'Tin Harbour'}],
                            'total': 1}, {}, None, '')
        d.results.set_statuses(d.status_for)
        row = d.results.rows[0]
        self.assertEqual(row.btn.text(), "Get it")
        asked = []
        with patch_gui('cli_json', lambda a, cb, *_x, **_k: asked.append(a)):
            row.btn.click()
        self.assertEqual(asked, [['--repack-page', 'tin-harbour', '--json']])
        self.assertEqual(row.state.text(), "Starting…")
        d.set_downloads(self._pipeline_data([self._deal_row(
            slug='tin-harbour', appid=None, title='Tin Harbour')])['pipeline'])
        self.assertEqual(row.state.text(), "Downloading 42% · Download done in about 10 min")
        self.assertEqual(row.btn.text(), "Cancel…")
        self.assertFalse(row.bar.isHidden())
        self.assertFalse(d._pending)                   # its card came: Starting… is done
        # Installed: the card's slug is the library's now; repack_slug keeps the row.
        now = time.time()
        d.set_downloads(self._pipeline_data([self._deal_row(
            slug='tin-harbour-lib', repack_slug='tin-harbour', appid=None, done=True,
            percent=100.0, installed=True,
            installed_at=datetime.fromtimestamp(now - 60).isoformat())], now)['pipeline'])
        self.assertEqual((row.state.text(), row.btn.text()), ("Ready to play", "Play"))
        # A day on (the card gone), the row's "In Nexus" mark says the rest.
        d.results.set_rows({'rows': [{'slug': 'tin-harbour', 'title': 'Tin Harbour',
                                      'marks': ['nexus']}], 'total': 1}, {}, None, '')
        d.set_downloads([], set())
        row = d.results.rows[0]
        self.assertEqual((row.state.text(), row.btn.isHidden()), ("In your library", True))

    def test_catalogue_panel_get_it_asks_first_for_hv(self):
        d = self.win.dealspage
        d.results.set_rows({'rows': [{'slug': 'tin-harbour', 'title': 'Tin Harbour',
                                      'hv': 'hv'}], 'total': 1}, {}, None, '')
        row = d.results.rows[0]
        page = {**self.FITS, 'hv': 'hv'}
        row.set_page(page)
        go = next(b for b in row.panel.findChildren(QPushButton) if b.text() == "Get it")
        calls = []
        with patch_gui('cli_json', self._cli(calls, page)):
            go.click()
        self.assertEqual([a[0] for a in calls], ['--repack-page'])     # asked, nothing grabbed
        self.assertTrue(self.win.sheet.isVisible())
        self.win.sheet.close_sheet()

    def test_get_it_cancel_keeps_the_data(self):
        d = self._deals()
        data = self._pipeline_data([self._deal_row()])
        self.win.downloads.data = data
        d.set_downloads(data['pipeline'])
        card = next(c for c in d._cards if c.item['appid'] == 10)
        self.assertIn("Cancel…", [t for t, _g, _f in card.repack_items()])
        self.assertNotIn("Get it", [t for t, _g, _f in card.repack_items()])
        sent = []
        with patch_gui('cli_json', lambda a, cb, *_x, **_k: sent.append(a)):
            next(f for t, _g, f in card.repack_items() if t == "Cancel…")()
            self.assertTrue(self.win.sheet.isVisible())
            rows = [b for b in self.win.sheet.findChildren(QPushButton)
                    if b.objectName() == 'SheetRow']
            self.assertEqual([r.full for r in rows],
                             ["Keep downloading", "Cancel, keep the files"])
            self.assertIs(QApplication.focusWidget(), rows[0])
            rows[1].click()
        self.assertEqual(sent, [['--torrent-remove', 'a' * 40, '--json']])   # no --delete-data

    def test_get_it_polls_fast_on_deals(self):
        w = self.win
        d = self._deals()
        data = {**self._pipeline_data([self._deal_row()]), 'configured': True}
        with mock.patch.object(d, 'load_catalogue'), mock.patch.object(d, 'refresh'):
            w.go(w.DEALS)
        with patch_gui('cli_json', lambda a, cb, *_x, **_k: cb(data, None)):
            w._torrent_polling = False
            w._poll_torrents()
        self.assertEqual(w._torrent_timer.interval(), 2000)
        card = next(c for c in d._cards if c.item['appid'] == 10)
        self.assertEqual(card.dl.text(), "Downloading 42% · Download done in about 10 min")
        # Paused: nothing moves, the usual pace.
        data = {**self._pipeline_data([self._deal_row(state='paused')]), 'configured': True}
        with patch_gui('cli_json', lambda a, cb, *_x, **_k: cb(data, None)):
            w._torrent_polling = False
            w._poll_torrents()
        self.assertGreater(w._torrent_timer.interval(), 2000)

    def _pipeline_data(self, rows, now=None):
        """`--torrents --all --json` as the CLI builds it (w-93's cards)."""
        from nexus import pipeline
        cards = pipeline.cards(rows, {}, now or time.time(), set())
        return {'torrents': rows, 'pipeline': cards, 'drives': [],
                'client': {'client': 'Transmission', 'version': '4.1.3', 'down': 0, 'up': 0}}

    def test_downloads_page_pipeline_sections(self):
        from nexus.gui.details import Disclosure
        for k in ('downloads_done', 'downloads_other'):
            Disclosure.OPEN.pop(k, None)
        w = self.win
        dl = w.downloads
        w.go(w.DOWNLOADS)
        self.assertEqual(w.current(), w.DOWNLOADS)
        dl.set_data({'torrents': [], 'error': {'kind': 'torrent', 'message': 'nope'},
                     'configured': False})
        self.assertFalse(dl.empty_host.isHidden())
        self.assertEqual(dl.empty.title.text(), "Connect your torrent client")
        dl.set_detected({'client': 'transmission', 'url': 'http://127.0.0.1:9091'})
        self.assertEqual(dl.empty.button.text(), "Use Transmission")
        a, o = 'a' * 40, 'b' * 40
        now = time.time()
        rows = [{'hash': a, 'name': 'Game A', 'title': 'Game A', 'percent': 50.0,
                 'done': False, 'state': 'downloading', 'rate': 2 << 20, 'eta': 600,
                 'tracked': True, 'auto_install': True, 'size': 5 << 30, 'installed': False},
                {'hash': o, 'name': 'Game B', 'percent': 100.0, 'done': True,
                 'state': 'paused', 'ratio': 0.57, 'tracked': False}]
        dl.set_data(self._pipeline_data(rows, now))
        QApplication.processEvents()
        self.assertTrue(dl.empty_host.isHidden())
        card = dl.cards[f'torrent:{a}']
        self.assertEqual(list(dl.rows), [o])                   # the client's own: Other
        self.assertFalse(dl.other_box.is_open)                 # starts collapsed
        self.assertTrue(dl.done_box.isHidden())
        self.assertEqual(dl.kick_progress.text(), "IN PROGRESS · 1")
        self.assertTrue(dl.kick_ready.isHidden())
        self.assertEqual(card.step.text(), "Downloading")
        self.assertIn("Download done in about 10 min", card.eta.text())
        self.assertEqual(dl.active_count(), 1)
        sent = []
        dl.control.connect(lambda *x: sent.append(x))
        pause = card.btns['pause']
        pause.click()
        dl.rows[o].btn_toggle.click()
        self.assertEqual(sent, [('pause', [a], False), ('resume', [o], False)])
        # A poll with the same data: the card and the focus stay.
        w.activateWindow()
        pause.setFocus()
        QApplication.processEvents()
        self.assertTrue(pause.hasFocus())
        dl.set_data(self._pipeline_data([dict(r) for r in rows], now))
        QApplication.processEvents()
        self.assertIs(dl.cards[f'torrent:{a}'], card)
        self.assertTrue(pause.hasFocus())
        # The install failed: Retry takes the focus before Pause hides.
        rows[0] = {**rows[0], 'done': True, 'percent': 100.0, 'state': 'seeding',
                   'install_started': datetime.fromtimestamp(now - 100).isoformat(),
                   'install_failed': datetime.fromtimestamp(now - 50).isoformat()}
        dl.set_data(self._pipeline_data(rows, now))
        QApplication.processEvents()
        self.assertIs(dl.cards[f'torrent:{a}'], card)
        self.assertEqual(card.step.text(), "The install didn't finish")
        self.assertTrue(pause.isHidden())
        self.assertTrue(card.btns['retry'].hasFocus())
        self.assertEqual(card.btns['retry'].objectName(), "Primary")
        self.assertNotIn('log', card.btns)                     # no job of this window

    def test_pipeline_card_actions_reach_cli(self):
        import tempfile
        from pathlib import Path
        from nexus.gui.common import cli_args
        w = self.win
        dl = w.downloads
        w.go(w.DOWNLOADS)
        now = time.time()
        with tempfile.TemporaryDirectory() as d:
            folder = Path(d, 'Game A')
            folder.mkdir()
            a = 'a' * 40
            iso = lambda t: datetime.fromtimestamp(t).isoformat(timespec='seconds')  # noqa: E731
            rows = [{'hash': a, 'name': 'Game A', 'title': 'Game A', 'slug': 'alpha',
                     'percent': 100.0, 'done': True, 'state': 'seeding', 'tracked': True,
                     'installed': False, 'path': str(folder),
                     'install_started': iso(now - 100), 'install_failed': iso(now - 50)},
                    {'hash': 'c' * 40, 'name': 'Old', 'title': 'Old', 'slug': 'gamma',
                     'tracked': True, 'installed': True, 'gone': True,
                     'installed_at': iso(now - 30 * 3600)}]
            started, asked, launched, revealed = [], [], [], []
            with mock.patch.object(w, '_start_install',
                                   lambda cmd, *x: started.append(cli_args(cmd))), \
                    patch_gui('cli_json', lambda args, cb, *_x, **_k: asked.append(args)), \
                    mock.patch.object(w, 'on_game_action',
                                      lambda act, g: launched.append((act, g['slug']))), \
                    mock.patch.object(w, '_reveal_game', revealed.append):
                dl.set_data(self._pipeline_data(rows, now))
                card = dl.cards[f'torrent:{a}']
                card.btns['retry'].click()
                card.btns['verify'].click()
                self.assertEqual(started[0][-2:], ['--from-torrent', a])
                self.assertEqual(started[1][-3:], ['--from-torrent', a, '--verify'])
                row = dl.done_rows['c' * 40]
                self.assertFalse(dl.done_box.isHidden())
                row.btn_play.click()
                row.btn_show.click()
                self.assertEqual((launched, revealed), ([('launch', 'gamma')], ['gamma']))
                w.activateWindow()
                dl.btn_clear.setFocus()
                QApplication.processEvents()
                dl.btn_clear.click()
                self.assertIn(['--torrent-clear-history', 'c' * 40, '--json'], asked)
                self.assertTrue(dl.done_box.isHidden())        # at once, before the poll
                fw = QApplication.focusWidget()                # not inside the hidden box
                self.assertTrue(fw is not None and fw.isVisible(), fw)
            # The CLI said no: a toast, and the row comes back.
            toasts = []
            with patch_gui('cli_json', lambda args, cb, *_x, **_k: cb(None, 'disk full')), \
                    mock.patch.object(w, 'toast', lambda *a, **k: toasts.append(a[0])):
                dl._cleared.clear()                        # the stub above never answered
                dl.set_data(self._pipeline_data(rows, now))
                dl.btn_clear.click()
            self.assertIn('c' * 40, dl.done_rows)
            self.assertFalse(dl.done_box.isHidden())
            self.assertIn("disk full", toasts[0])
            # The poll shows the mark: hidden for good, _cleared forgets it.
            dl._cleared.add('c' * 40)
            rows[1] = {**rows[1], 'history_cleared': iso(now)}
            dl.set_data(self._pipeline_data(rows, now))
            self.assertEqual(dl._cleared, set())
            self.assertTrue(dl.done_box.isHidden())

    def test_other_torrents_filter_and_seeding_name(self):
        dl = self.win.downloads
        now = time.time()
        rows = [{'hash': f'{i:040x}', 'name': f'linux-distro-{i}.iso', 'percent': 100.0,
                 'done': True, 'state': 'seeding', 'tracked': False} for i in range(9)]
        seed = {'hash': 'e' * 40, 'name': 'Old [x]', 'title': 'Old', 'tracked': True,
                'installed': True, 'done': True, 'state': 'seeding', 'percent': 100.0,
                'installed_at': datetime.fromtimestamp(now - 30 * 3600).isoformat()}
        dl.set_data(self._pipeline_data(rows + [seed], now))
        self.assertEqual(dl.rows['e' * 40].name.text(), "Old · seeding")
        self.assertIn("Game installed", dl.rows['e' * 40].state.text())
        self.assertIn('e' * 40, dl.done_rows)                  # the game; above: its torrent
        self.assertFalse(dl.other_filter.isHidden())           # 10 rows: a filter
        dl.other_filter.setText("distro-3")
        self.assertEqual([h for h, w in dl.rows.items() if not w.isHidden()], [f'{3:040x}'])
        dl.other_filter.setText("nothing like it")
        self.assertFalse(dl.other_none.isHidden())
        dl.set_data(self._pipeline_data(rows[:2], now))        # short again: no filter
        self.assertTrue(dl.other_filter.isHidden())
        self.assertEqual(dl.other_filter.text(), '')
        self.assertTrue(all(not w.isHidden() for w in dl.rows.values()))

    def test_torrent_poll_speeds_up_near_the_finish(self):
        w = self.win
        row = {'hash': 'a' * 40, 'name': 'G', 'done': False, 'state': 'downloading',
               'eta': 600, 'percent': 99.0}
        others = [{'name': 'transmission-qt', 'pid': 2, 'config_dir': '/q'}]
        data = {'torrents': [row], 'client': {'client': 'Transmission', 'config_dir': '/d',
                                              'others': others}}
        with patch_gui('cli_json', lambda a, cb, *_x: cb(data, None)), \
                mock.patch.object(w, '_showing', lambda page: False):
            w._torrent_polling = False
            w._poll_torrents()
            self.assertEqual(w._torrent_timer.interval(), 10_000)
            row['eta'] = 8
            w._poll_torrents()
            self.assertEqual(w._torrent_timer.interval(), 2000)
            row.update(done=True, eta=None, state='seeding', percent=100.0)
            w._poll_torrents()
            self.assertEqual(w._torrent_timer.interval(), 60_000)
        self.assertIn("transmission-qt", w.downloads.others.text())
        self.assertFalse(w.downloads.others.isHidden())

    def test_finished_download_installs_once_and_says_which_torrent(self):
        import tempfile
        from pathlib import Path
        w = self.win
        with tempfile.TemporaryDirectory() as d:
            folder = Path(d, 'Game [FitGirl Repack]')
            folder.mkdir()
            row = {'hash': 'c' * 40, 'name': folder.name, 'path': str(folder), 'done': True,
                   'tracked': True, 'auto_install': True, 'installed': False, 'state': 'seeding'}
            started = []
            data = {'torrents': [row], 'client': {}}
            from nexus import torrent
            torrent.save_tracked({'c' * 40: {'name': folder.name, 'auto_install': True,
                                             'installed': False},
                                  'd' * 40: {'name': 'Other', 'auto_install': True,
                                             'installed': False}})
            self.addCleanup(torrent.TRACKED.unlink, missing_ok=True)
            with patch_gui('cli_json', lambda a, cb, *_x: cb(data, None)), \
                    mock.patch.object(w, '_start_install', lambda cmd, *a: started.append(cmd)):
                w._torrent_polling = False
                w._poll_torrents()
                w._torrent_polling = False
                w._poll_torrents()                                   # not twice
                self.assertEqual(len(started), 1)
                self.assertTrue(torrent.load_tracked()['c' * 40].get('install_started'))
                # The background agent claimed this one first: the window leaves it.
                self.assertTrue(torrent.claim_install('d' * 40))
                data['torrents'] = [dict(row, hash='d' * 40), row]
                w._torrent_polling = False
                w._poll_torrents()
                self.assertEqual(len(started), 1)
                data['torrents'] = [row]
                self.assertEqual(started[0][-2:], ['--from-torrent', 'c' * 40])
                self.assertNotIn('--torrent-done', sum(started, []))
                # One that already started (and failed) waits for "Install it now".
                w._torrents_started.clear()
                row['install_started'] = '2026-10-17T18:21:05'
                w._torrent_polling = False
                w._poll_torrents()
                self.assertEqual(len(started), 1)
                w._download_action('install', row)
                self.assertEqual(len(started), 2)

    def test_background_agent_messages_are_checked(self):
        import tempfile
        from pathlib import Path
        from nexus import torrent
        w = self.win
        shown, started = [], []
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(w, '_repack_ready', shown.append), \
                mock.patch.object(w, '_start_install', lambda cmd, *a: started.append(cmd)), \
                mock.patch.object(w, 'bring_to_front') as front:
            w.handle_remote(['--agent-ready', json.dumps({'path': d, 'name': 'G'})])
            w.handle_remote(['--agent-ready', 'not json'])
            w.handle_remote(['--agent-ready', json.dumps({'path': d + '/nope', 'name': 'G'})])
            self.assertEqual([c['name'] for c in shown], ['G'])
            torrent.save_tracked({'e' * 40: {'name': 'G', 'installed': False}})
            self.addCleanup(torrent.TRACKED.unlink, missing_ok=True)
            w.handle_remote(['--agent-install', d, 'e' * 40])       # the agent never claimed it
            self.assertEqual(started, [])
            self.assertTrue(torrent.claim_install('e' * 40))
            w.handle_remote(['--agent-install', d, 'e' * 40])
            w.handle_remote(['--agent-install', d, 'e' * 40])       # once
            self.assertEqual(len(started), 1)
            self.assertEqual(started[0][-2:], ['--from-torrent', 'e' * 40])
            front.assert_not_called()                               # never steals focus

    def test_alerts_section_saves_to_config(self):
        st = self.win.settings
        saved = []
        with patch_gui('save_config', saved.append), \
                patch_gui('load_config', return_value={'alerts_atl': True, 'alerts_fitgirl': True,
                                                       'alerts_repack_updates': True,
                                                       'alerts_proton': True,
                                                       'alerts_sale_min_cut': 30}):
            st.load()
            self.assertEqual(saved, [])                             # loading saves nothing
            self.assertEqual(st.al_sale.currentData(), 30)          # a hand-set value is kept
            st.al_proton.setChecked(False)                          # saved as it changes
            self.assertEqual({k: v for k, v in saved[-1].items() if k[0] == 'alerts'},
                             {('alerts', 'proton'): False})
            st.al_sale.setCurrentIndex(st.al_sale.findData(50))
            st.al_sale.activated.emit(st.al_sale.currentIndex())
        # (load_config is fixed here, so proton still differs from it)
        self.assertEqual({k: v for k, v in saved[-1].items() if k[0] == 'alerts'},
                         {('alerts', 'proton'): False, ('alerts', 'sale_min_cut'): 50})

    def test_free_alert_switch_saves_alerts_free(self):
        st = self.win.settings
        saved = []
        with patch_gui('save_config', saved.append), \
                patch_gui('load_config', return_value={}):
            st.load()
            self.assertFalse(st.al_free.isChecked())                # off by default
            self.assertEqual(saved, [])
            st.al_free.setChecked(True)
        self.assertEqual({k: v for k, v in saved[-1].items() if k[0] == 'alerts'},
                         {('alerts', 'free'): True})

    @linux_features
    def test_agent_switch_asks_before_turning_on(self):
        st = self.win.settings
        calls = []
        with patch_gui('cli_json', lambda args, cb, *_a: calls.append(args)):
            st.set_agent_status({'enabled': False, 'systemd': True})
            st.agent.setChecked(True)
            self.assertEqual(calls, [])                              # a question first
            self.assertFalse(st.agent.isChecked())
            self.assertTrue(self.win.modal.isVisible())
            self.assertEqual(self.win.modal.primary.text(), "Turn it on")
            self.win.modal.primary.click()
            self.assertEqual(calls, [['--agent-enable', '--json']])
            st.set_agent_status({'enabled': True, 'systemd': True, 'running': True})
            st.agent.setChecked(False)
            self.assertEqual(calls[-1], ['--agent-disable', '--json'])

    def test_first_close_asks_about_the_tray_once(self):
        """w-106: with a tray available and no choice made, the first close
        asks in the in-window modal; the answer is remembered either way."""
        w = self.win
        w.prefs.close_to_tray_set = False
        with patch_gui('tray_available', lambda: True), \
                patch_gui('notify_desktop', lambda *a: None), \
                mock.patch.object(w.prefs, 'save'):
            w.close()
            self.assertTrue(w.modal.isVisible())
            self.assertEqual(w.modal.primary.text(), "Keep running")
            self.assertIsNone(w.tray)
            w.modal.primary.click()                      # Keep running
            self.assertTrue(w.prefs.close_to_tray_set)
            self.assertTrue(w.prefs.controls['close_to_tray'])
            self.assertIsNotNone(w.tray)
            self.assertFalse(w.isVisible())              # hidden to the tray
            w.show_from_tray()
            w.close()                                     # second close: no question
            self.assertFalse(w.modal.isVisible())
            w._apply_controls({'close_to_tray': False})
            w.show()
        w.prefs.close_to_tray_set = False
        w.prefs.controls['close_to_tray'] = False
        with patch_gui('tray_available', lambda: True), \
                mock.patch.object(w.prefs, 'save'), \
                mock.patch.object(w, 'quit_after_jobs') as quit_now:
            w.close()
            self.assertTrue(w.modal.isVisible())
            w.modal.btn_extra.click()                    # Quit
            self.assertTrue(w.prefs.close_to_tray_set)
            self.assertFalse(w.prefs.controls['close_to_tray'])
            self.assertIsNone(w.tray)
            self.assertFalse(w.isVisible())              # really closed
            w.show()
            w.close()                                     # remembered: no question
            self.assertFalse(w.modal.isVisible())
        w.show()

    def test_empty_library_hint_follows_repack_mode(self):
        from nexus.gui.widgets import empty_state_text
        self.assertIn("Install a repack", empty_state_text(None)[1])
        off = empty_state_text(None, repacks=False)[1]
        self.assertNotIn("repack", off.lower())
        self.assertIn("Scan", off)
        self.assertEqual(empty_state_text("No match", repacks=False)[0], "No match")

    def test_unset_tray_choice_is_told_from_false(self):
        import tempfile
        from pathlib import Path
        from nexus.gui.prefs import LibraryPrefs as Prefs
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / 'library.json'
            with mock.patch.object(Prefs, 'PATH', path), \
                    mock.patch.object(Prefs, 'save', self._saved[1]):
                p = Prefs()
                self.assertFalse(p.close_to_tray_set)
                p.save()                                  # unset stays unset on disk
                self.assertNotIn('close_to_tray', json.loads(path.read_text())['controls'])
                self.assertFalse(Prefs().close_to_tray_set)
                p.close_to_tray_set = True
                p.save()
                self.assertIs(json.loads(path.read_text())['controls']['close_to_tray'], False)
                self.assertTrue(Prefs().close_to_tray_set)

    def test_close_goes_to_the_tray_when_asked(self):
        w = self.win
        with patch_gui('tray_available', lambda: True), \
                patch_gui('notify_desktop', lambda *a: None):
            w._apply_controls({'close_to_tray': True})
            self.assertIsNotNone(w.tray)
            w.close()
            self.assertFalse(w.isVisible())                 # hidden, still running
            self.assertFalse(w._quitting)
            w.tray._fill()
            texts = [a.text() for a in w.tray.menu.actions() if a.text()]
            self.assertEqual(texts[0], "Show Nexus")
            self.assertIn("Alpha", texts)                    # recently played, installed
            self.assertEqual(texts[-1], "Quit Nexus")
            w.tray.add_ready({'path': '/r/G', 'name': 'G'})
            w.tray._fill()
            self.assertIn("Install G", [a.text() for a in w.tray.menu.actions()])
            w.show_from_tray()
            self.assertTrue(w.isVisible())
            w._apply_controls({'close_to_tray': False})
            self.assertIsNone(w.tray)
        self.assertEqual(nx.recent_games([
            {'slug': 'a', 'last_played': '2026-01-01', 'launcher': '/a', 'source': 'nexus'},
            {'slug': 'b', 'last_played': '2026-02-01', 'launcher': '/b', 'source': 'nexus'},
            {'slug': 'c', 'source': 'nexus', 'launcher': '/c'}]), [
            {'slug': 'b', 'last_played': '2026-02-01', 'launcher': '/b', 'source': 'nexus'},
            {'slug': 'a', 'last_played': '2026-01-01', 'launcher': '/a', 'source': 'nexus'}])

    def test_quit_from_the_tray_really_quits(self):
        w = self.win
        with patch_gui('tray_available', lambda: True):
            w._apply_controls({'close_to_tray': True})
            w.quit_from_tray()
            self.assertFalse(w.isVisible())
            self.assertFalse(w._tray_quit)
            w._apply_controls({'close_to_tray': False})

    def test_tray_menu_entries_do_their_thing(self):
        w = self.win
        launched, started = [], []
        with patch_gui('tray_available', lambda: True), \
                mock.patch.object(w, 'on_game_action',
                                  side_effect=lambda what, g: launched.append(g['slug'])), \
                mock.patch.object(w, '_start_install',
                                  side_effect=lambda cmd, name, slug: started.append(name)):
            w._apply_controls({'close_to_tray': True})
            t = w.tray
            t.add_ready({'path': '/r/G', 'name': 'G'})
            t._fill()
            acts = {a.text(): a for a in t.menu.actions() if a.text()}
            acts["Alpha"].trigger()
            acts["Install G"].trigger()
            self.assertEqual(launched, ['alpha'])
            self.assertEqual(started, ['G'])
            self.assertEqual(t.ready, [])                   # offered once
            self.assertIs(nx.Tray.current, t)
            w._apply_controls({'close_to_tray': False})
        self.assertIsNone(nx.Tray.current)

    def test_notifications_without_notify_send(self):
        """Windows: the tray icon says it when the tray is on, else a toast
        (platform.notify_local); notify-send stays first where it exists."""
        from PyQt6.QtWidgets import QSystemTrayIcon
        from nexus import platform
        from nexus.gui import widgets
        w = self.win
        with mock.patch.object(widgets.shutil, 'which', return_value=None), \
                mock.patch.object(platform, 'notify_local') as toast:
            self.assertFalse(nx.tray.tray_message("T", "B"))      # no tray yet
            widgets.notify_desktop("T", "B")
            toast.assert_called_once_with("T", "B")
            toast.reset_mock()
            with patch_gui('tray_available', lambda: True), \
                    mock.patch.object(QSystemTrayIcon, 'supportsMessages', return_value=True):
                w._apply_controls({'close_to_tray': True})
                with mock.patch.object(w.tray.icon, 'showMessage') as show:
                    widgets.notify_desktop("T", "B")
                show.assert_called_once()
                self.assertEqual(show.call_args[0][:2], ("T", "B"))
                toast.assert_not_called()
                w._apply_controls({'close_to_tray': False})
        with mock.patch.object(widgets.shutil, 'which', return_value='/usr/bin/notify-send'), \
                mock.patch.object(widgets.QProcess, 'startDetached') as det, \
                mock.patch.object(platform, 'notify_local') as toast:
            widgets.notify_desktop("T", "B")
        self.assertEqual(det.call_args[0][0], 'notify-send')
        toast.assert_not_called()

    def test_a_second_hidden_launch_stays_in_the_tray(self):
        with mock.patch.object(self.win, 'bring_to_front') as front:
            self.win.handle_remote(['--hidden'])
            front.assert_not_called()
            self.win.handle_remote([])
            front.assert_called_once()

    def test_start_with_windows_needs_no_question_and_turns_the_tray_on(self):
        from nexus import features
        w = self.win
        calls = []

        def cli(args, cb, *_a):
            calls.append(args)
            cb({'startup': True, 'systemd': False, 'enabled': args[0] == '--agent-enable',
                'errors': []}, '')
        with mock.patch.object(features, 'FEATURES', frozenset()), \
                patch_gui('cli_json', cli), patch_gui('tray_available', lambda: True), \
                mock.patch.object(w, 'toast') as toast:
            w._apply_controls({'close_to_tray': False})
            w._background_changed('agent', True)
            self.assertEqual(calls, [['--agent-enable', '--json']])
            self.assertFalse(w.modal.isVisible())                # no question first
            self.assertTrue(w.prefs.controls['close_to_tray'])   # where Nexus starts
            self.assertIsNotNone(w.tray)
            self.assertTrue(w.settings.tray.isChecked())
            self.assertIn("sign in", toast.call_args[0][0])
            w._background_changed('agent', False)
            self.assertEqual(calls[-1], ['--agent-disable', '--json'])
            self.assertTrue(w.prefs.controls['close_to_tray'])   # left as it is
            w._apply_controls({'close_to_tray': False})

    def test_first_library_load_fills_art_once(self):
        # `_art_filled` was also the name of the callback method, so the
        # getattr guard always saw a (truthy) bound method and never ran (w-10).
        from nexus.gui import win_library
        w = self.win
        w.__dict__.pop('_art_filled', None)
        w.config = {**w.config, 'api_key': 'k'}
        asked = []

        class Now:
            @staticmethod
            def singleShot(_ms, fn):
                fn()
        with mock.patch.object(win_library, 'QTimer', Now), \
                patch_gui('cli_json', lambda args, cb, *_a: asked.append(args[0])):
            w._on_library({'games': fake_games(), 'disks': []}, '')
            w._on_library({'games': fake_games(), 'disks': []}, '')
        self.assertEqual(asked.count('--fill-art'), 1)
        self.assertIs(w._art_filled, True)

    def test_the_window_stands_in_for_the_agent_on_windows(self):
        from nexus import features, instance
        from nexus.gui import win_downloads
        w = self.win
        asked = []
        alerts = [{'kind': 'atl', 'key': 'atl:1', 'title': 'One', 'text': 'One is at its low'},
                  {'kind': 'proton', 'key': 'p:1', 'title': 'GE', 'text': 'GE is out'}]
        w.config = {**w.config, 'api_key': 'k', 'gamedb_enabled': False}
        with mock.patch.object(instance, 'agent_running', return_value=False), \
                patch_gui('cli_json', lambda args, cb, *_a: asked.append(args[0])):
            with mock.patch.object(features, 'FEATURES', frozenset()):
                for _ in range(win_downloads.STANDIN_ART_EVERY):
                    w._check_repack_feed()
                self.assertEqual(w._feed_timer.interval(), win_downloads.STANDIN_MS)
                self.assertEqual(asked.count('--fill-art'), 1)       # every 6 h
                self.assertEqual(asked.count('--check-alerts'),
                                 win_downloads.STANDIN_ART_EVERY)
                self.assertEqual(asked.count('--game-facts'),
                                 win_downloads.STANDIN_ART_EVERY)        # every check
            with mock.patch.object(features, 'FEATURES', features.ALL):
                w._check_repack_feed()
                self.assertEqual(w._feed_timer.interval(), 6 * 3600 * 1000)   # Linux as before
        said = []
        with patch_gui('notify_desktop', lambda t, b: said.append(t)), \
                mock.patch.object(w, 'toast'):
            w._alerts_checked({'alerts': alerts}, '')
            self.assertEqual(said, [])                       # the window is showing
            w.hide()
            w._alerts_checked({'alerts': alerts}, '')
            w.show()
        self.assertEqual(said, ["Nexus", "Nexus"])

    def test_free_alert_toast_has_a_free_action(self):
        w = self.win
        w.config = {**w.config, 'gamedb_enabled': True}
        w.dealspage.set_gamedb(True)
        w.dealspage._section = 'deals'
        w.show()
        toasts = []
        one = {'kind': 'free', 'title': 'Epic One', 'text': 'New free game on Epic: Epic One'}
        with mock.patch.object(w, 'toast', lambda *a: toasts.append(a)):
            w._alerts_checked({'alerts': [one]}, '')
            w._alerts_checked({'alerts': [one, one, one, one]}, '')
        self.assertEqual(toasts[0][0], "New free game on Epic: Epic One.")
        self.assertEqual(toasts[1][0],
                         "4 new free games to claim: Epic One, Epic One, Epic One…")
        self.assertEqual([t for t, _fn in toasts[0][2]], ["Free"])
        with patch_gui('cli_json', lambda *a, **k: None):
            toasts[0][2][0][1]()                                  # the action
        self.assertEqual((w.current(), w.dealspage.section()), (w.DEALS, 'free'))

    def test_facts_fill_skips_with_an_agent_or_a_game(self):
        from nexus import instance
        w = self.win
        w.config = {**w.config, 'gamedb_enabled': False}
        for agent, playing, want in ((False, False, 1), (True, False, 0), (False, True, 0)):
            asked = []
            with mock.patch.object(instance, 'agent_running', return_value=agent), \
                    mock.patch.object(w, '_playing', playing), \
                    patch_gui('cli_json', lambda args, cb, *_a: asked.append(args)):
                w._check_repack_feed()
            facts = [a for a in asked if a[0] == '--game-facts']
            self.assertEqual(len(facts), want, (agent, playing))
            if facts:
                self.assertEqual(facts[0], ['--game-facts', '--fill', '30', '--json'])

    def test_shift_click_selects_a_range_and_batch_is_gated(self):
        w = self.win
        w.go(w.LIBRARY)
        w.apply_filter()
        order = [g['slug'] for g in w._shown_games]
        self.assertGreaterEqual(len(order), 3)
        S, N = Qt.KeyboardModifier.ShiftModifier, Qt.KeyboardModifier.NoModifier
        w._tile_clicked(w.game(order[0]), N)
        w._tile_clicked(w.game(order[2]), S)
        self.assertEqual(w.selected, order[:3])
        # A Steam game in the selection: repack-only batch actions aren't offered.
        games = [w.game(s) for s in order[:3]]
        mixed = any(g.get('source') != 'nexus' for g in games)
        self.assertEqual(w.batch_applies('steam', games), not mixed)
        self.assertTrue(w.batch_applies('collection', games))
        repacks = [g for g in w._games if g.get('source', 'nexus') == 'nexus']
        w._playing = {repacks[0]['slug']}
        w._mark_states()
        ran = []
        with mock.patch.object(w, 'run', lambda args, *a, **k: ran.append(args)):
            w._batch_action('art', repacks)
        self.assertEqual(ran, [['--refetch-art', g['slug']] for g in repacks])   # not gated
        ran.clear()
        with mock.patch.object(w, 'run', lambda args, *a, **k: ran.append(args)):
            w._batch_action('uninstall', repacks)
            self.assertTrue(w.modal.isVisible())                # asks first
            self.assertTrue(w.modal.primary.text().startswith("Uninstall"))
            w.modal.primary.click()
        self.assertEqual(ran, [['--uninstall', g['slug'], '--yes', '--save-backup']
                               for g in repacks[1:]])           # the running one is skipped
        w._playing = set()
        w._mark_states()

    def test_bulk_uninstall_says_what_another_launcher_keeps(self):
        """An adopted game's files are Heroic's: the confirm says they stay."""
        w = self.win
        mine = {'slug': 'zz-mine', 'source': 'nexus', 'display_name': 'Mine'}
        kept = {'slug': 'zz-kept', 'source': 'nexus', 'display_name': 'Kept',
                'managed_by': 'heroic'}
        asked = []
        with mock.patch.object(w, 'confirm', lambda title, text, *a, **k: asked.append(text)):
            w._batch_action('uninstall', [mine, {**mine, 'slug': 'zz-mine2'}])
            w._batch_action('uninstall', [mine, kept])
        self.assertIn("Their folders and prefixes are deleted", asked[0])
        self.assertNotIn("Heroic", asked[0])
        self.assertNotIn("Their folders and prefixes are deleted", asked[1])
        self.assertIn("Heroic keeps", asked[1])

    def test_crash_helper_after_a_quick_exit(self):
        w = self.win
        g = w.game('alpha')
        toasts = []
        with mock.patch.object(w, 'toast', lambda text, kind, act=None, t=0:
                               toasts.append((text, [a[0] for a in act or []]))), \
                patch_gui('last_exit_code', lambda slug: 3):
            w._after_session(g, 8)
            w._after_session(g, 300)                            # a real session: nothing
            w._trying['alpha'] = 'GE-Proton11-9'
            w._after_session(g, 120)
        self.assertEqual(toasts[0], ("Alpha closed after 8 s (exit code 3).",
                                     ["Show log", "Try another Proton…"]))
        self.assertEqual(len(toasts), 2)
        self.assertIn("ran with GE-Proton11-9", toasts[1][0])
        self.assertEqual(toasts[1][1], ["Use it"])
        steam = w.game('steam-1')
        with mock.patch.object(w, 'toast', lambda *a, **k: toasts.append(a)):
            w._after_session(steam, 3)                          # not a launcher we own
        self.assertEqual(len(toasts), 2)

    def test_command_palette_games_actions_and_commands(self):
        from PyQt6.QtTest import QTest
        w = self.win
        w.open_palette()
        p = w.palette
        self.assertTrue(p.isVisible())
        QTest.keyClicks(p.edit, "alph")
        self.assertEqual(p.current().title, "Alpha")
        QTest.keyClick(p.edit, Qt.Key.Key_Tab)                 # its actions
        self.assertIs(p._game['slug'], 'alpha')
        titles = [p.list.item(i).data(Qt.ItemDataRole.UserRole).title
                  for i in range(p.list.count())]
        self.assertIn("Favourite", titles)
        QTest.keyClick(p.edit, Qt.Key.Key_Escape)              # back to everything
        self.assertIsNone(p._game)
        self.assertTrue(p.isVisible())
        QTest.keyClicks(p.edit, "settings")
        self.assertTrue(any(p.list.item(i).data(Qt.ItemDataRole.UserRole).kind
                            in ('setting', 'page') for i in range(p.list.count())))
        p.edit.clear()
        QTest.keyClicks(p.edit, "surprise")
        self.assertEqual(p.current().key, 'cmd:surprise')
        with mock.patch.object(w, 'surprise') as surprise:
            p._all = nx.page_entries(w)                         # the entry holds the patched slot
            p._refill()
            QTest.keyClick(p.edit, Qt.Key.Key_Return)
        surprise.assert_called_once()
        self.assertFalse(p.isVisible())
        self.assertEqual(w.prefs.palette_recent[0], 'cmd:surprise')

    # ---- Ctrl+K universal search (w-189) ----
    def _palette(self, text=''):
        """Open Ctrl+K, run its late pass now, type `text`."""
        w = self.win
        w.open_palette()
        p = w.palette
        p._late_timer.stop()
        p._run_late()
        if text:
            QTest.keyClicks(p.edit, text)
        p.flush()
        return p

    @staticmethod
    def _entries(p, kind=None):
        p.flush()
        es = [p.list.item(i).data(Qt.ItemDataRole.UserRole) for i in range(p.list.count())]
        return [e for e in es if kind is None or e.kind == kind]

    def _wish_and_news(self):
        w = self.win
        w.nav[w.DEALS].setVisible(True)
        w.nav[w.NEWS].setVisible(True)
        w.dealspage.res = {'summary': {'wishlist': [
            {'appid': 10, 'title': "Lantern Quest",
             'price': {'current': 6.0, 'currentStr': "€6.00", 'onSale': True, 'cutPct': 40,
                       'atHistoricalLow': True}}]}}
        w.dealspage._loaded = True
        w.newspage.items = [{'title': "Lantern Quest gets a sequel", 'source': "Gaming News",
                             'link': 'https://example.invalid/lq'}]
        w.newspage._loaded = True

    def test_palette_headings_skipped_by_arrows(self):
        p = self._palette()
        self.assertEqual(p.headings(), ["PAGES & COMMANDS"])
        p.edit.clear()
        p = self._palette("a")
        self.assertGreaterEqual(len(p.headings()), 2)
        self.assertTrue(p.list.item(0).data(nx.palette.HEAD))
        self.assertFalse(p.list.item(0).flags() & Qt.ItemFlag.ItemIsEnabled)
        self.assertNotEqual(p.current().kind, 'heading')
        seen = set()
        for _ in range(p.list.count() + 2):
            QTest.keyClick(p.edit, Qt.Key.Key_Down)
            e = p.current()
            self.assertNotEqual(e.kind, 'heading')
            seen.add(e.kind)
        self.assertGreaterEqual(len(seen), 2)                   # crossed a heading
        QTest.keyClick(p.edit, Qt.Key.Key_Up)
        self.assertNotEqual(p.current().kind, 'heading')

    def test_palette_setting_row_opens_scrolled_and_flashes(self):
        w = self.win
        row = w.settings.rows['look.corners']
        p = self._palette(row.title.text())
        self.assertIn("SETTINGS", p.headings())
        es = [e for e in self._entries(p, 'setting') if e.key == 'set:look.corners']
        self.assertEqual(len(es), 1)
        self.assertEqual(es[0].hint, w.settings.categories['look'].title)
        p.list.setCurrentRow(next(i for i in range(p.list.count())
                                  if self._entries(p)[i].key == 'set:look.corners'))
        QTest.keyClick(p.edit, Qt.Key.Key_Return)
        self.assertFalse(p.isVisible())
        self.assertEqual(w.current(), w.SETTINGS)
        self.assertEqual(w.settings.current_category(), 'look')
        QApplication.processEvents()                            # the scroll waits a pass
        self.assertIsNone(w.settings._scroll_row)
        self.assertEqual(row.lit(), 1.0)                        # no motion: held...
        row._flash_off.timeout.emit()
        self.assertEqual(row.lit(), 0.0)                        # ...then gone
        self.assertEqual(w.prefs.palette_recent[0], 'set:look.corners')
        self.assertIn('set:look', [e.key for e in self._entries(self._palette("look and feel"))])

    def test_palette_owned_games_listed(self):
        w = self.win
        games = fake_games() + [
            {'slug': 'owned-1', 'display_name': 'Ownly Thing', 'source': 'steam', 'appid': 7,
             'installed': False},
            {'slug': 'alpha-2', 'display_name': 'Alpha', 'source': 'steam', 'appid': 8,
             'dup_of': 'alpha'}]
        w._on_library({'games': games, 'disks': []}, '')
        p = self._palette("ownly")
        e = p.current()
        self.assertEqual(e.key, 'game:owned-1')
        self.assertEqual(e.hint, "Steam  ·  not installed")
        p.edit.clear()
        QTest.keyClicks(p.edit, "alpha")
        self.assertEqual([e.key for e in self._entries(p, 'game')], ['game:alpha'])  # not the dup
        p.edit.clear()
        QTest.keyClicks(p.edit, "ownly")
        QTest.keyClick(p.edit, Qt.Key.Key_Return)                # still its actions
        self.assertEqual(p._game['slug'], 'owned-1')

    def test_palette_category_and_collection_open_page(self):
        w = self.win
        w.prefs.collections = {'Cosy': ['alpha', 'gamma']}
        w._on_library({'games': fake_games(), 'disks': []}, '')
        p = self._palette("cosy")
        self.assertIn("CATEGORIES", p.headings())
        e = p.current()
        self.assertEqual((e.key, e.kind), ('cat:col:Cosy', 'category'))
        QTest.keyClick(p.edit, Qt.Key.Key_Return)
        self.assertEqual(w.current(), w.LIBRARY)
        self.assertEqual(w._cat_key, 'col:Cosy')
        self.assertEqual(w.prefs.palette_recent[0], 'cat:col:Cosy')
        p = self._palette("steam")
        self.assertIn('cat:src:steam', [e.key for e in self._entries(p, 'category')])

    def test_palette_categories_memoised(self):
        from nexus import categories
        w = self.win
        with mock.patch('nexus.categories.categories', wraps=categories.categories) as hub:
            w._groups_memo = None
            first = w._all_groups()
            self.assertIs(w._all_groups(), first)
            self._palette("a")
            self.assertEqual(hub.call_count, 1)
            w._on_library({'games': fake_games(), 'disks': []}, '')   # a new library list
            w._all_groups()
            self.assertEqual(hub.call_count, 2)
            w.prefs.collections = {'New': []}
            w._all_groups()
            self.assertEqual(hub.call_count, 3)

    def test_palette_deals_and_news_from_loaded_data(self):
        w = self.win
        self._wish_and_news()
        p = self._palette("lantern")
        self.assertEqual(p.headings()[:2], ["DEALS", "NEWS"])
        deal = self._entries(p, 'deal')[0]
        self.assertEqual(deal.hint, "-40%  ·  €6.00  ·  lowest ever")
        self.assertEqual(self._entries(p, 'news')[0].hint, "Gaming News")
        self.assertEqual([e.kind for e in self._entries(self._palette("lq"))
                          if e.kind in ('deal', 'news')], [])     # word starts only
        before = list(w.prefs.palette_recent)
        p = self._palette("lantern")
        QTest.keyClick(p.edit, Qt.Key.Key_Return)                 # the deal
        self.assertEqual(w.current(), w.DEALS)
        self.assertEqual(w.dealspage.search.text(), "Lantern Quest")
        self.assertEqual((w.dealspage._view, w.dealspage._query), ('grid', "lantern quest"))
        with mock.patch.object(w.newspage, 'open_item') as open_item:
            p = self._palette("lantern sequel")
            self.assertEqual(p.current().kind, 'news')
            QTest.keyClick(p.edit, Qt.Key.Key_Return)
        self.assertEqual(w.current(), w.NEWS)
        open_item.assert_called_once_with(w.newspage.items[0])
        self.assertEqual(w.prefs.palette_recent, before)          # not remembered

    def test_palette_warms_unloaded_sources_once(self):
        w = self.win
        w.nav[w.DEALS].setVisible(True)
        w.nav[w.NEWS].setVisible(True)
        with mock.patch.object(w.dealspage, 'refresh') as deals, \
                mock.patch.object(w.newspage, 'refresh') as news:
            p = self._palette()
            p._run_warm()
            deals.assert_not_called()                             # nothing typed yet
            QTest.keyClicks(p.edit, "lan")
            self.assertTrue(p._warm_timer.isActive())             # once typing pauses
            p._warm_timer.stop()
            p._run_warm()
            QTest.keyClicks(p.edit, "t")
            self.assertFalse(p._warm_timer.isActive())
            p._run_warm()
            deals.assert_called_once_with()
            news.assert_called_once_with()
        w.dealspage._busy = True
        p.edit.clear()
        QTest.keyClicks(p.edit, "lantern")
        p.flush()
        self.assertEqual(p.list.item(p.list.count() - 1).text(), "Loading deals…")
        w.dealspage._busy = False
        top = p.current().key
        QTest.keyClick(p.edit, Qt.Key.Key_Down)                   # chosen: kept on reload
        kept = p.current().key
        self.assertNotEqual(kept, top)                            # the palette's, not SpatialNav's
        self._wish_and_news()
        w.dealspage.loaded.emit()                                 # the answer: listed now
        self.assertTrue(self._entries(p, 'deal'))
        self.assertEqual(p.current().key, kept)
        self.assertNotIn("Loading deals…", [p.list.item(i).text() for i in range(p.list.count())])

    def test_palette_top_hit_chosen_unless_you_moved(self):
        w = self.win
        p = self._palette("lantern")
        self._wish_and_news()
        w.dealspage.loaded.emit()
        first = next(e for e in self._entries(p) if e.enabled)
        self.assertEqual(p.current().key, first.key)              # the top hit, not a stale row
        QTest.keyClick(p.edit, Qt.Key.Key_Down)
        moved = p.current().key
        self.assertNotEqual(moved, first.key)
        w.newspage.loaded.emit()
        self.assertEqual(p.current().key, moved)
        QTest.keyClicks(p.edit, " q")                             # a new query: top hit again
        self.assertEqual(p.current().key, next(e for e in self._entries(p) if e.enabled).key)

    def test_palette_enter_right_after_open_sees_late_rows(self):
        w = self.win
        self.assertFalse(w.page_built(w.SETTINGS))
        w.open_palette()
        p = w.palette
        self.assertTrue(p._late_timer.isActive())
        QTest.keyClicks(p.edit, "corners")
        QTest.keyClick(p.edit, Qt.Key.Key_Return)                 # before the late pass ran
        self.assertEqual(w.current(), w.SETTINGS)
        self.assertTrue(w.settings._loaded)                       # loaded, not only built
        self.assertEqual(w.prefs.palette_recent[0], 'set:look.corners')

    def test_palette_late_pass_loads_settings(self):
        w = self.win
        self._palette()
        self.assertTrue(w.page_built(w.SETTINGS))
        self.assertTrue(w.settings._loaded)

    def test_palette_pick_that_cannot_open_not_remembered(self):
        w = self.win
        w.prefs.collections = {'Cosy': ['alpha', 'gamma']}
        w._on_library({'games': fake_games(), 'disks': []}, '')
        before = list(w.prefs.palette_recent)
        with mock.patch.object(w, 'open_category', return_value=False):
            p = self._palette("cosy")
            QTest.keyClick(p.edit, Qt.Key.Key_Return)
        self.assertEqual(w.prefs.palette_recent, before)
        p = self._palette("corners")
        w.settings.rows['look.corners'].set_available(False)      # stopped applying meanwhile
        QTest.keyClick(p.edit, Qt.Key.Key_Return)
        self.assertEqual(w.prefs.palette_recent, before)

    def test_palette_category_memo_follows_members_and_friends(self):
        from nexus import categories
        w = self.win
        w.prefs.collections = {'Cosy': ['alpha']}
        w._on_library({'games': fake_games(), 'disks': []}, '')
        with mock.patch('nexus.categories.categories', wraps=categories.categories) as hub:
            w._all_groups()
            w._all_groups()
            self.assertEqual(hub.call_count, 1)
            w.prefs.collections['Cosy'].append('gamma')          # in place, same names
            w._collections_changed()
            w._all_groups()
            self.assertEqual(hub.call_count, 2)
            with mock.patch.object(nx.FRIENDS, 'public_ids', return_value={'765'}):
                w._all_groups()
            self.assertEqual(hub.call_count, 3)

    # ---- Ctrl+K verbs (w-194) ----
    def _verb_rows(self, p):
        return [e for e in self._entries(p) if e.kind == 'verb']

    def test_palette_verb_uninstall_opens_modal(self):
        w = self.win
        p = self._palette("uninstall alph")
        self.assertIn("ACTIONS", p.headings())
        self.assertEqual(p.current().kind, 'verb')
        self.assertEqual(p.current().title, "Uninstall Alpha…")
        QTest.keyClick(p.edit, Qt.Key.Key_Return)
        self.assertFalse(p.isVisible())
        self.assertTrue(w.modal.isVisible())
        self.assertEqual(w.modal.primary.text(), "Uninstall")
        w.modal.cancel()

    def test_palette_verb_move_opens_target_chooser(self):
        w = self.win
        w._games[0]['owned_dir'] = True                          # alpha: a folder Nexus owns
        with mock.patch.object(w, '_choose_move_target') as choose:
            p = self._palette("move alpha")
            self.assertEqual(p.current().title, "Move Alpha to another drive…")
            QTest.keyClick(p.edit, Qt.Key.Key_Return)
        choose.assert_called_once()
        self.assertEqual(choose.call_args[0][0]['slug'], 'alpha')
        p = self._palette("move beta")                            # Steam moves its own
        self.assertEqual(self._verb_rows(p), [])

    def test_palette_verb_shows_preview_line(self):
        p = self._palette("backup alpha")
        self.assertEqual(p.current().kind, 'verb')
        self.assertFalse(p.preview.isHidden())
        self.assertEqual(p.preview.text(), "Copy Alpha's saves into a new save backup now")
        p.edit.clear()
        QTest.keyClicks(p.edit, "alpha")
        p.flush()
        self.assertTrue(p.preview.isHidden())                     # a plain row says nothing

    def test_palette_verb_not_in_recent(self):
        w = self.win
        before = list(w.prefs.palette_recent)
        with mock.patch.object(w, 'run') as run:
            p = self._palette("backup alpha")
            QTest.keyClick(p.edit, Qt.Key.Key_Return)
        self.assertEqual(run.call_args[0][0], ['--backup-saves', 'alpha'])
        self.assertEqual(w.prefs.palette_recent, before)
        self.assertEqual(p.recent, before)

    @linux_features
    def test_palette_verb_proton_runs_named_build(self):
        w = self.win
        asked = []

        def fake(args, cb, *a, **k):
            asked.append(args)
            cb({'protons': [{'name': 'GE-Proton9-20'}, {'name': 'GE-Proton10-3'}]}, None)
        with patch_gui('cli_json', fake), mock.patch.object(w, 'run') as run:
            p = self._palette("proton ge alpha")
            self.assertEqual(p.current().title, "Play Alpha with GE-Proton10-3")
            self.assertEqual(p.preview.text(), "Play Alpha with GE-Proton10-3 from now on")
            QTest.keyClick(p.edit, Qt.Key.Key_Return)
        self.assertIn(['--list-protons', '--json'], asked)
        self.assertEqual(run.call_args[0][0], ['--proton', 'alpha', 'GE-Proton10-3'])

    def test_palette_windows_lists_only_its_verbs(self):
        from nexus import features
        w = self.win
        with mock.patch.object(features, 'FEATURES', features.WINDOWS):
            for q in ("proton", "proton alpha", "base", "base alpha"):
                p = self._palette(q)
                self.assertEqual([e for e in self._entries(p) if e.kind in ('verb', 'note')],
                                 [], q)
                p.edit.clear()
            p = self._palette("uninstall")
            self.assertEqual([e.title for e in self._entries(p, 'note')],
                             ["Uninstall: type a game's name"])
        with mock.patch.object(features, 'FEATURES', features.ALL):
            self.assertIn('proton', w._palette_verb_words())

    def test_palette_hides_sources_that_are_off(self):
        w = self.win
        self._wish_and_news()
        w.nav[w.DEALS].setVisible(False)
        w.nav[w.NEWS].setVisible(False)
        w.dealspage._loaded = w.newspage._loaded = False
        with mock.patch.object(w.dealspage, 'refresh') as deals, \
                mock.patch.object(w.newspage, 'refresh') as news:
            p = self._palette("lantern")
            p._warm_timer.stop()
            p._run_warm()
        deals.assert_not_called()
        news.assert_not_called()
        self.assertEqual(self._entries(p, 'deal') + self._entries(p, 'news'), [])
        self.assertNotIn('page:deals', [e.key for e in self._entries(self._palette("deals"))])

    def test_settings_import_shows_the_plan_then_restarts(self):
        w = self.win
        calls = []
        plan = {'ok': True, 'replace': ['/c/config.toml'], 'keep_secrets': ['gamedb.token'],
                'games_added': ['a'], 'games_here': [], 'games_missing': [
                    {'slug': 'g', 'name': 'Gone', 'was': '/x'}], 'sessions_added': 0, 'art': 0}

        def fake(args, cb, *_a):
            calls.append(args)
            cb(plan if '--dry-run' in args else {'ok': True}, None)
        with patch_gui('cli_json', fake), mock.patch.object(w, 'restart') as restart:
            w._import_settings('/t/s.tar.gz')
            self.assertEqual(calls, [['--import-settings', '/t/s.tar.gz', '--dry-run', '--json']])
            self.assertTrue(w.modal.isVisible())
            texts = " ".join(l.text() for l in w.modal.findChildren(QLabel))
            self.assertIn("Gone", texts)
            self.assertEqual(w.modal.primary.text(), "Import and restart")
            w.modal.primary.click()
            self.assertEqual(calls[-1], ['--import-settings', '/t/s.tar.gz', '--json'])
            restart.assert_called_once()

    def test_restart_starts_the_gui_without_a_shell(self):
        # It used to be `sh -c 'sleep 2; exec nexus'`, which can't run on
        # Windows (w-16). Now the new window waits for this one itself.
        from nexus import platform
        from nexus.gui import window as W
        started = []

        class Proc:
            @staticmethod
            def startDetached(program, args):
                started.append([program, *args])
                return True
        for argv in (['/src/bin/nexus'], [r'C:\Py\pythonw.exe', r'C:\src\nexus\gui\__main__.py']):
            started.clear()
            with mock.patch.object(W, 'QProcess', Proc), \
                    mock.patch.object(platform, 'gui_command', return_value=argv), \
                    mock.patch.object(self.win, 'quit_after_jobs') as quit_:
                self.win.restart()
            self.assertEqual(started, [[*argv, '--restarted']])
            quit_.assert_called_once()

    def test_a_restarted_window_waits_for_the_old_one(self):
        from nexus.gui import app
        answers = iter([True, True, False])
        with mock.patch.object(app.instance_mod, 'window_running', lambda: next(answers)), \
                mock.patch.object(app.time, 'sleep') as sleep:
            app.wait_for_exit()
        self.assertEqual(sleep.call_count, 2)

    def test_first_run_setup_walks_through_and_saves(self):
        """Repack path: facts and the library counts arrive, the client pre-
        picks repacks, a drive and Connect services are answered, Open my
        library saves only what changed and lands on Home."""
        import os
        from pathlib import Path
        w = self.win
        facts = {'edition': 'linux', 'default_base': '/home/u/Games',
                 'drives': [{'id': 'r', 'path': '/', 'fs': 'btrfs', 'free': 2e11, 'total': 9e11,
                             'folder': '/home/u/Games', 'default': True, 'steam_games': 1,
                             'warnings': []},
                            {'id': 'g', 'path': '/mnt/g', 'fs': 'ext4', 'free': 1e12,
                             'total': 2e12, 'folder': '/mnt/g/Games', 'default': False,
                             'steam_games': 0, 'warnings': []}],
                 'torrent': {'client': 'transmission', 'url': 'http://127.0.0.1:9091',
                             'configured': False, 'download_dir': '/home/u/dl', 'error': None},
                 'needs': [{'status': 'fail', 'title': 'Proton', 'detail': 'none installed',
                            'fix': 'Install GE-Proton', 'actions': [
                                {'label': 'Install GE-Proton',
                                 'args': ['--proton-install', 'latest'], 'steam': False}]}],
                 'repacks_was': None}
        asked, saved = [], []

        def cli(args, cb, *_a, **_k):
            asked.append(args)
            if args[0] == '--setup-facts':
                cb(facts, None)
        class Calls(list):
            def add(self, *args):
                self.append(args)
        jobs_seen = Calls()
        w.setup.request.connect(jobs_seen.add)
        from nexus.gui import window as window_mod
        start = dict(window_mod.load_config())     # a first run: nothing chosen yet, whatever
        start.update(torrent_client=None, torrent_url=None, install_base=None,   # earlier
                     scan_dir=None, repacks=True)  # tests in this process saved
        with patch_gui('cli_json', cli), patch_gui('save_config', saved.append), \
                mock.patch.object(window_mod, 'load_config', lambda: dict(start)), \
                mock.patch.object(w, 'set_appearance') as look, \
                mock.patch.object(w, 'run'):
            w.open_setup()
            self.assertEqual(w.current(), w.SETUP)
            self.assertIn(['--setup-facts', '--json'], asked)
            st = w.setup
            w._on_library({'games': fake_games(), 'disks': []}, '')
            self.assertTrue(st.found.findChildren(nx.setup.SourceTile))
            self.assertIs(st.fork.currentData(), True)
            self.assertTrue(st.btn_next.isEnabled())
            st._next()
            self.assertEqual(st.key(), 'where')
            st.drives.group.button(st.drives.findData('g')).click()
            self.assertEqual(st.folder_label.text(), '/mnt/g/Games')
            fix = st._rows(st.need_rows)[0].buttons[0][0]
            fix.click()
            self.assertEqual((fix.text(), fix.isEnabled()), ("Started", False))
            self.assertEqual(jobs_seen[0][0], ['--proton-install', 'latest'])
            st._next()
            st.theme.setCurrentIndex(st.theme.findData('dawn'))
            st._next()
            self.assertEqual(st.key(), 'services')
            self.assertTrue(st.btn_skip_all.isHidden())
            self.assertEqual(st.btn_next.text(), "Open my library")
            st.services[0].fields[0].setText('sgdbkey')
            st._next()                                         # Open my library
        u = saved[0]
        self.assertEqual(u[('install', 'base')], '/mnt/g/Games')
        self.assertEqual(u[('torrent', 'client')], 'transmission')
        self.assertEqual(u[('install', 'scan_dir')], '/home/u/dl')
        self.assertEqual(u[('steamgriddb', 'api_key')], 'sgdbkey')
        self.assertNotIn(('repacks', 'enabled'), u)            # on, as the default
        self.assertNotIn(('steam', 'web_api_key'), u)          # empty: nothing
        self.assertTrue(w.prefs.setup_done)
        self.assertEqual(w.current(), w.HOME)
        self.assertEqual(look.call_args[0][0]['theme'], 'dawn')
        # Shown again only when nothing exists yet and setup wasn't done.
        w.prefs.setup_done = False
        with mock.patch.dict(os.environ, {'NEXUS_NO_SETUP': ''}), \
                mock.patch.object(type(w.prefs), 'PATH', Path('/nonexistent/library.json')), \
                patch_gui('CONFIG_PATH', Path('/nonexistent/config.toml')):
            self.assertTrue(w._first_run)
            w.prefs.setup_done = True
            self.assertFalse(w._first_run)

    def test_setup_skip_on_step_one_writes_nothing(self):
        """Skip on How you play ends setup and skips Connect services too."""
        w = self.win
        saved = []
        with patch_gui('cli_json', lambda *a, **k: None), \
                patch_gui('save_config', saved.append), mock.patch.object(w, 'set_appearance'):
            w.open_setup()
            w.setup.services[0].fields[0].setText('typed-but-skipped')
            w.setup.btn_skip_all.click()
        self.assertEqual(saved, [])
        self.assertTrue(w.prefs.setup_done)
        self.assertEqual(w.current(), w.HOME)

    def test_setup_secrets_go_to_the_private_config(self):
        """Connect services through the real save_config: the keys land in
        config.toml, 0600, under the sections CONFIG_SECRETS names; a Steam
        key turns Friends on, Game-db its switch (user 2026-11-11)."""
        import stat
        import tempfile
        import tomllib
        from pathlib import Path
        from nexus.cli.info import CONFIG_SECRETS
        from nexus.gui import config as gconfig
        w = self.win
        d = tempfile.mkdtemp()
        self.addCleanup(__import__('shutil').rmtree, d, True)
        path = Path(d) / 'config.toml'
        key, token = 'B' * 32, 'gdb_' + 'y' * 43
        with patch_gui('cli_json', lambda *a, **k: None), \
                mock.patch.object(gconfig, 'CONFIG_PATH', path), \
                mock.patch.object(w, 'set_appearance'), mock.patch.object(w, 'reload_library'):
            w.open_setup()
            st = w.setup
            st.fork.group.button(st.fork.findData(False)).click()
            st.show_step(2)
            self.assertEqual(st.key(), 'services')
            _sgdb, steam, gdb = st.services
            steam.fields[0].setText(key)
            gdb.fields[0].setText('https://g.lan')
            gdb.fields[1].setText(token)
            st.btn_next.click()
        if os.name == 'posix':
            self.assertFalse(path.stat().st_mode & (stat.S_IRWXG | stat.S_IRWXO))
        data = tomllib.loads(path.read_text())
        self.assertEqual(data['steam']['web_api_key'], key)
        self.assertEqual(data['gamedb'], {'url': 'https://g.lan', 'token': token,
                                          'enabled': True})
        self.assertIs(data['friends']['enabled'], True)
        self.assertIs(data['repacks']['enabled'], False)
        self.assertNotIn('steamgriddb', data)                # left empty: nothing
        secret = {(s, k) for s, k, _w in CONFIG_SECRETS}
        self.assertLessEqual({('steam', 'web_api_key'), ('gamedb', 'token')}, secret)

    def test_setup_pad_order_and_back(self):
        """B goes back a step (never out of setup), LB / RB don't leave it;
        each step's pad order follows the design and starts on its pick."""
        w = self.win
        with patch_gui('cli_json', lambda *a, **k: None), mock.patch.object(w, 'set_appearance'):
            w.open_setup()
            st = w.setup
            st.set_facts({'default_base': '/g', 'drives': [], 'needs': [], 'torrent': None,
                          'repacks_was': True}, '')
            self.assertIs(w.default_focus(), st.fork.group.checkedButton())
            chain = st.focus_chain()
            self.assertEqual(chain[:2], st.fork.cards())
            self.assertEqual(chain[2:-2], list(st.integrations.values()))
            self.assertEqual(chain[-2:], [st.btn_skip_all, st.btn_next])
            st._next()
            self.assertEqual(st.key(), 'where')
            chain = st.focus_chain()
            self.assertEqual(chain[0], st.drives.cards()[0])
            self.assertIs(st.default_focus(), st.drives.cards()[0])
            self.assertIn(st.btn_change, chain)
            self.assertEqual(chain[-3:], [st.btn_skip_all, st.btn_back, st.btn_next])
            w._pad_action('page-next')
            self.assertEqual(w.current(), w.SETUP)
            w._escape()                                     # B
            self.assertEqual((w.current(), st.key()), (w.SETUP, 'play'))
            w._escape()
            self.assertEqual((w.current(), st.key()), (w.SETUP, 'play'))
            st._next()
            st._next()
            self.assertEqual(st.key(), 'look')
            self.assertIs(st.default_focus(), st.theme.group.checkedButton())
            chain = st.focus_chain()
            self.assertEqual(chain[:len(st.theme.cards())], st.theme.cards())
            self.assertLess(chain.index(st.agent), chain.index(st.stats.cards()[0]))
            st._next()
            self.assertEqual(st.key(), 'services')
            self.assertIs(st.default_focus(), st.btn_next)
            self.assertEqual(st.focus_chain()[-2:], [st.btn_back, st.btn_next])

    def test_first_run_theatre_waits_for_setup(self):
        """--theatre on a first run: setup first, Theatre once it's done."""
        w = self.win
        w._theatre_wanted = True
        with patch_gui('cli_json', lambda *a, **k: None), \
                mock.patch.object(w, 'set_appearance'), \
                mock.patch.object(w, 'set_theatre') as theatre:
            w.open_setup()
            theatre.assert_not_called()
            w.setup._skip()
        theatre.assert_called_once_with(True)
        self.assertFalse(w._theatre_wanted)

    def test_remove_with_files_asks_first(self):
        w = self.win
        with patch_gui('cli_json', lambda *a, **k: None):
            w._torrent_control('remove', ['a' * 40], True)
        self.assertTrue(w.modal.isVisible())
        rows = [b.text() for b in w.modal.findChildren(QPushButton) if not b.isHidden()]
        self.assertEqual(rows, ["Cancel", "Remove and delete files"])
        self.assertIs(QApplication.focusWidget(), w.modal.btn_cancel)    # danger: Cancel first
        w.modal.cancel()

    def test_starts_on_home(self):
        self.assertEqual(self.win.current(), self.win.HOME)
        self.assertEqual(self.win.tabs.current(), self.win.HOME)
        self.assertFalse(self.win.dashboard.stage.art.isHidden())
        self.assertFalse(self.win.dashboard.stage.isHidden())        # the top of Home
        self.assertFalse(hasattr(self.win.homeview, 'hero'))

    def test_every_page(self):
        for key in self.win.pages:
            self.win.go(key)
            self.assertEqual(self.win.current(), key)
            expect = key if key in self.win.TABS else ''
            self.assertEqual(self.win.tabs.current(), expect)
            for p, icon in self.win.icons.items():
                self.assertEqual(icon.isChecked(), p == key)

    def test_pad_paging_cycles_tabs(self):
        self.win.go(self.win.HOME)
        self.win._pad_action('page-next')
        self.assertEqual(self.win.current(), self.win.LIBRARY)
        self.win._pad_action('page-prev')
        self.win._pad_action('page-prev')
        self.assertIn(self.win.current(), self.win.TABS)

    def test_escape_returns_home(self):
        self.win.go(self.win.SETTINGS)
        self.win._escape()
        self.assertEqual(self.win.current(), self.win.HOME)

    def test_details_shared_and_hidden_elsewhere(self):
        game = self.win._games[0]
        self.win._tile_activated(game)
        QApplication.processEvents()
        self.assertTrue(self.win.details.isVisible())
        self.win.go(self.win.HEALTH)
        self.assertFalse(self.win.details.isVisible())
        self.win.go(self.win.LIBRARY)
        self.assertTrue(self.win.details.isVisible())

    def test_details_width_follows_the_window(self):
        """30 % of the window, 440-560 px, until you drag it (420-640);
        a width saved before w-54 (under 420) gives way to the default."""
        w, d = self.win, self.win.details
        self.assertEqual([d.default_width(x) for x in (1000, 1366, 1600, 1920, 2560)],
                         [440, 440, 480, 560, 560])
        self.assertEqual((d.minimumWidth(), d.maximumWidth()), (420, 640))
        for saved, want in ((None, 480), (380, 480), (600, 600), (900, 640)):
            w.details.setVisible(False)
            w.prefs.library_state = {**w.prefs.library_state, 'details_w': saved}
            w.resize(1600, 900)
            QApplication.processEvents()
            w._tile_activated(w._games[0])
            QApplication.processEvents()
            self.assertEqual(d.width(), want, saved)
        w.prefs.library_state = {**w.prefs.library_state, 'details_w': None}

    def test_home_rows_and_tiles(self):
        tiles = self.win.homeview.tiles
        self.assertIn('alpha', tiles)
        rows = [r for r in self.win.homeview.findChildren(nx.ShelfRow)]
        self.assertTrue(rows)
        self.assertTrue(any(t.kind == 'wide' for ts in tiles.values() for t in ts))

    def test_search_jumps_to_library(self):
        self.win.go(self.win.HOME)
        self.win.search.setText('alp')
        self.assertEqual(self.win.current(), self.win.LIBRARY)
        self.win.apply_filter()
        self.assertEqual(list(self.win.library.tiles), ['alpha'])

    def test_compact_topbar(self):
        """w-118: the merged bar. The current page shows its label, the
        others their icon; a narrow window folds that label and Search's
        word, and every control still fits."""
        w = self.win
        w.go(w.LIBRARY)
        w.resize(1440, 850)
        QApplication.processEvents()
        labels = {k: b.text() for k, b in zip(w.tabs.keys(), w.tabs.buttons())}
        self.assertEqual(labels, {w.HOME: "", w.LIBRARY: "Library", w.DEALS: "", w.NEWS: ""})
        self.assertEqual(w.btn_install.text(), "")                  # Install: an icon
        self.assertEqual(w.btn_install.accessibleName(), "Install")
        self.assertEqual(w.topbar.search_btn.text(), "Search")
        self.assertIs(w.topbar.page_tabs(), w.cat_tabs)              # the Library's tabs ride along
        for width in (900, 860):
            w.resize(width, 600)
            QApplication.processEvents()
            self.assertEqual(w.tabs.item(w.LIBRARY).text(), "", width)
            self.assertEqual(w.topbar.search_btn.text(), "", width)
            self.assertLessEqual(w.btn_install.geometry().right(), w.topbar.width(), width)
        w.go(w.HOME)
        self.assertIsNone(w.topbar.page_tabs())                      # Home has none
        self.assertTrue(w.topbar.tabs_sep.isHidden())
        w.resize(1300, 850)
        QApplication.processEvents()
        self.assertEqual(w.tabs.item(w.HOME).text(), "Home")

    def test_search_button_opens_and_folds(self):
        w = self.win
        w.activateWindow()
        bar = w.topbar
        self.assertTrue(bar.search.isHidden())
        bar.search_btn.click()
        self.assertFalse(bar.search.isHidden())
        self.assertTrue(bar.search_btn.isHidden())
        self.assertIs(QApplication.focusWidget(), bar.search)
        w.go(w.HOME)
        w.dashboard.setFocus()
        QApplication.processEvents()
        QApplication.processEvents()
        self.assertTrue(bar.search.isHidden())                       # left empty: folds back
        w.search.setText("alp")                                      # typed from elsewhere
        self.assertFalse(bar.search.isHidden())

    def test_page_tabs_fold_into_more(self):
        """w-118: at 900 px (and at Size 1.25-1.5) the Library's pins fold
        into More before anything else; Browse, All games and the current
        tab stay."""
        w = self.win
        w.prefs.collections = {f'Shelf number {i}': [] for i in range(6)}
        w._mirror_collections()
        w.prefs.category_pins = [f'col:Shelf number {i}' for i in range(6)]
        w.go(w.LIBRARY)
        w.resize(1900, 900)
        w.apply_filter()
        QApplication.processEvents()
        tabs = w.cat_tabs
        wide = list(tabs.folded)
        w.resize(900, 700)
        QApplication.processEvents()
        self.assertTrue(tabs.folded)
        self.assertGreaterEqual(len(tabs.folded), len(wide))
        self.assertFalse(tabs.more.isHidden())
        for k in ('browse', 'games'):
            self.assertNotIn(k, tabs.folded)
            self.assertFalse(tabs.button(k).isHidden())
        self.assertLessEqual(tabs.more.geometry().right(), tabs.width())
        self.assertLessEqual(w.btn_install.geometry().right(), w.topbar.width())
        picked = []
        tabs.picked.connect(picked.append)
        tabs.picked.emit(tabs.folded[-1])                            # a menu pick is a tab pick
        self.assertEqual(picked, [tabs.folded[-1]])

    def test_dashboard_edit_mode(self):
        d = self.win.dashboard
        self.win.prefs.dashboard = nx.dash_kind_defaults()     # not the user's own layout
        d.relayout(force=True)
        self.assertFalse(d.editing)
        d.set_editing(True)
        self.assertFalse(d.widgets['system'].editbar.isVisibleTo(d))   # only the selected card's bar
        d.select('system')
        self.assertTrue(d.widgets['system'].editbar.isVisibleTo(d))
        before = [i['id'] for i in self.win.prefs.dashboard]
        d._edit('news', 'left')
        after = [i['id'] for i in self.win.prefs.dashboard]
        self.assertLess(after.index('news'), before.index('news'))
        d._edit('news', 'hide')
        self.assertTrue(next(i for i in self.win.prefs.dashboard if i['id'] == 'news')['hidden'])
        self.assertFalse(d.widgets['news'].isVisibleTo(d))
        d._edit('news', 'show')
        self.assertTrue(d.widgets['news'].isVisibleTo(d))
        d.set_editing(False)
        self.assertFalse(d.widgets['system'].editbar.isVisibleTo(d))

    def test_dashboard_widgets_fill(self):
        d = self.win.dashboard
        self.assertTrue(d.widgets['stage'].isVisibleTo(d))           # has games
        self.assertFalse(d.widgets['favourites'].isVisibleTo(d))     # none: stays out
        self.assertIn('alpha', self.win.homeview.tiles)

    # ---- w-85: the Stage ----
    def _stage(self):
        w = self.win
        w.prefs.dashboard = nx.dash_kind_defaults()     # not the user's own layout
        w.dashboard.refresh()
        QApplication.processEvents()
        return w, w.dashboard.stage

    def test_stage_follows_the_continue_row(self):
        w, stage = self._stage()
        w.activateWindow()
        art, row = stage.art, stage.row
        self.assertEqual(row.title, "Continue")
        self.assertEqual([t.game['slug'] for t in row.tiles], ['alpha', 'steam-1'])
        self.assertEqual(art.game['slug'], 'alpha')                 # the last played
        self.assertFalse(art.timer.isActive())                      # nothing moves on its own
        for x in (art.btn_prev, art.btn_next, art.dots):
            self.assertTrue(x.isHidden())
        self.assertIs(row.parentWidget(), art)                      # Cinematic: on the art
        tiles = [id(t) for t in row.tiles]
        tile = row.tiles[1]
        tile.setFocus()
        QApplication.processEvents()
        if QApplication.focusWidget() is not tile:                  # offscreen lost activation
            row.focused.emit(tile)
        self.assertEqual(art.game['slug'], 'steam-1')               # follows focus
        self.assertEqual([id(t) for t in row.tiles], tiles)         # the row isn't rebuilt
        had = QApplication.focusWidget()
        w._home_sig = None
        w.apply_filter()                                            # a full refresh
        QApplication.processEvents()
        self.assertEqual([id(t) for t in row.tiles], tiles)
        self.assertEqual(art.game['slug'], 'steam-1')               # the stage stays
        self.assertIs(QApplication.focusWidget(), had)
        other = next(t for t in w.homeview.findChildren(nx.GameTile)
                     if not stage.isAncestorOf(t) and not t.pending
                     and t.game['slug'] != 'steam-1')
        other.setFocus()
        QApplication.processEvents()
        self.assertEqual(art.game['slug'], 'steam-1')               # another shelf: stays
        self.assertFalse(art.timer.isActive())

    def test_stage_hover_dwell(self):
        from PyQt6.QtCore import QEvent, QPointF
        from PyQt6.QtGui import QEnterEvent
        from nexus.gui import motion as motion_mod
        w, stage = self._stage()
        art, row = stage.art, stage.row
        tile = row.tiles[1]

        def enter():
            QApplication.sendEvent(tile, QEnterEvent(QPointF(5, 5), QPointF(5, 5), QPointF(5, 5)))
        with mock.patch.object(motion_mod, 'MOTION', True):
            enter()
            self.assertTrue(stage._dwell.timer.isActive())
            self.assertEqual(stage._dwell.timer.interval(), 350)     # a resting mouse
            self.assertEqual(art.game['slug'], 'alpha')             # not yet
            QApplication.sendEvent(tile, QEvent(QEvent.Type.Leave))
            self.assertFalse(stage._dwell.timer.isActive())         # passed over: nothing
            enter()
            stage._dwell.timer.stop()
            stage._dwell._fire()
            self.assertEqual(art.game['slug'], 'steam-1')
            row.focused.emit(row.tiles[0])
            self.assertEqual(stage._dwell.timer.interval(), 140)     # the pad is quicker
            stage._dwell.cancel()
            self.assertEqual(art.game['slug'], 'steam-1')

    def test_stage_pins_the_running_game(self):
        w, stage = self._stage()
        art, row = stage.art, stage.row
        tiles = [id(t) for t in row.tiles]
        g = w.game('steam-1')
        rebuilt = []
        real = w.homeview.set_games
        with mock.patch.object(w, 'run', lambda *a, **k: None), \
                mock.patch.object(w.homeview, 'set_games',
                                  lambda *a, **k: (rebuilt.append(1), real(*a, **k))):
            self._play(w, g)
            QApplication.processEvents()
        self.assertEqual(rebuilt, [])                               # the fast path
        self.assertTrue(art.is_pinned())
        self.assertEqual(art.game['slug'], 'steam-1')
        self.assertIn("NOW PLAYING", art.kicker.text())
        self.assertTrue(stage._clock.isActive())                    # the minutes move on
        art.tick()
        self.assertIn("42 MIN", art.kicker.text())
        self.assertFalse(art.btn.isEnabled())                       # it runs already
        row.focused.emit(row.tiles[0])                              # alpha
        self.assertEqual(art.game['slug'], 'steam-1')               # pinned: focus doesn't move it
        self.assertEqual([id(t) for t in row.tiles], tiles)

    def test_stage_keeps_focus_when_its_game_starts(self):
        w, stage = self._stage()
        w.activateWindow()
        art = stage.art
        art.btn.setFocus()
        QApplication.processEvents()
        if QApplication.focusWidget() is not art.btn:
            self.skipTest("offscreen gave no focus")
        with mock.patch.object(w, 'run', lambda *a, **k: None):
            self._play(w, w.game('alpha'))
        self.assertFalse(art.btn.isEnabled())
        self.assertIs(QApplication.focusWidget(), art.btn_details)  # moved before disabling

    def test_stage_sizes_and_hide(self):
        w, stage = self._stage()
        d = w.dashboard
        row = stage.row
        tiles = [id(t) for t in row.tiles]
        vh = w.homeview.viewport().height()

        def item():
            return next(i for i in w.prefs.dashboard if i['id'] == 'stage')
        d.set_editing(True)
        self.assertEqual(stage.btn_size.text(), "Cinematic")
        self.assertEqual(stage.art.maximumHeight(), nx.stage_height('cinematic', vh))
        self.assertTrue(all(f.role == 'scrim' for f in row.fades.values()))
        stage.btn_size.click()
        self.assertEqual(item()['size'], 'wide')
        self.assertEqual(stage.btn_size.text(), "Wide")
        self.assertIs(row.parentWidget(), stage)                    # under the art
        self.assertEqual(stage.art.maximumHeight(), nx.stage_height('wide', vh))
        self.assertTrue(all(f.role == 'bg' for f in row.fades.values()))
        self.assertEqual([k for k, *_ in nx.dash_pack(d.items, 3)][:1], ['stage'])
        stage.btn_size.click()
        self.assertEqual(item()['size'], 'banner')
        self.assertEqual(stage.btn_size.text(), "Banner")
        self.assertEqual(stage.art.maximumHeight(), 250)
        self.assertEqual(stage.art.facts.count(), 0)                # no fact pills
        stage.btn_size.click()
        self.assertEqual(item()['size'], 'cinematic')
        self.assertIs(row.parentWidget(), stage.art)                # back on the art
        self.assertGreater(stage.art.facts.count(), 0)
        self.assertEqual([id(t) for t in row.tiles], tiles)         # same row all along
        d._edit('stage', 'hide')
        self.assertTrue(item()['hidden'])
        self.assertTrue(stage.isHidden())
        self.assertFalse(d.gallery.tile('stage').on_home)           # the gallery offers it (w-158)
        d.set_editing(False)
        w.go(w.HOME)
        f = w.default_focus()
        self.assertIsInstance(f, nx.GameTile)                       # the first tile, not the stage
        self.assertFalse(stage.isAncestorOf(f))
        d._edit('stage', 'show')
        self.assertFalse(stage.isHidden())
        self.assertIs(w.default_focus(), stage.art.btn)

    # ---- Stage styles, backgrounds, density (w-90) ----
    def _stage_item(self):
        return next(i for i in self.win.prefs.dashboard if i['id'] == 'stage')

    def test_stage_style_and_background_buttons(self):
        """The edit bar reads Cinematic | More; More lists Style (Row on art /
        Clean), Background (Game art, Pinned art = the shown game, Accent
        gradient, Plain) and Size as radios (w-159)."""
        w, stage = self._stage()
        d, art, row = w.dashboard, stage.art, stage.row
        tiles = [id(t) for t in row.tiles]
        vh = w.homeview.viewport().height()
        d.set_editing(True)
        bar = stage.editbar.layout()
        order = [bar.itemAt(i).widget() for i in range(bar.count())
                 if bar.itemAt(i).widget() is not None]
        self.assertLess(order.index(stage.btn_size), order.index(stage.btn_more))
        m = _more(self.win, 'stage')
        self.assertTrue(m["Row on art"].isChecked())
        self.assertTrue(m["Game art"].isChecked())
        self.assertNotIn("Background", [b.text() for b in d.widgets['news'].editbar.findChildren(QPushButton)])
        # Clean: the row is a shelf under the art, with the page's fades.
        m["Clean"].click()
        self.assertEqual(self._stage_item()['style'], 'clean')
        self.assertIs(row.parentWidget(), stage)
        self.assertTrue(all(f.role == 'bg' and f.grad is None for f in row.fades.values()))
        self.assertEqual(art.maximumHeight(), max(nx.stage_height('cinematic', vh, 'clean'),
                                                  art.layout().minimumSize().height()))
        self.assertEqual([id(t) for t in row.tiles], tiles)         # never rebuilt
        m["Row on art"].click()
        self.assertEqual(self._stage_item()['style'], 'row')
        self.assertIs(row.parentWidget(), art)
        # Background: Pinned art pins the game shown.
        shown = art.game['slug']
        m["Pinned art"].click()
        self.assertEqual((self._stage_item()['bg'], self._stage_item()['pin']), ('pinned', shown))
        self.assertEqual(art.property('bgmode'), 'art')
        self.assertIn("PINNED", art.kicker.text())
        m["Accent gradient"].click()
        self.assertEqual(self._stage_item()['bg'], 'gradient')
        self.assertNotIn('pin', self._stage_item())
        self.assertEqual(art.property('bgmode'), 'gradient')
        self.assertTrue(art.logo.isHidden())                       # off the art: words
        self.assertFalse(art.title.isHidden())
        self.assertEqual(art.title.text(), art.game['display_name'])
        self.assertEqual({s: f.grad for s, f in row.fades.items()},
                         {'left': ('dusk', 0), 'right': ('dusk', 1)})
        self.assertEqual(art.maximumHeight(), max(nx.stage_height('cinematic', vh),
                                                  art.layout().minimumSize().height()))
        m["Plain"].click()
        self.assertEqual(self._stage_item()['bg'], 'surface')
        self.assertEqual(art.property('bgmode'), 'surface')
        self.assertTrue(all(f.role == 'surface' for f in row.fades.values()))
        m["Game art"].click()
        self.assertEqual(self._stage_item()['bg'], 'art')
        self.assertEqual(art.property('bgmode'), 'art')
        self.assertTrue(all(f.role == 'scrim' for f in row.fades.values()))
        self.assertEqual([id(t) for t in row.tiles], tiles)
        d.set_editing(False)

    def test_more_menu_options_come_from_the_spec(self):
        """w-137, w-159: a radio group for every OPTION_BAR key on every widget,
        only for the specs that list that option (Pick's vibe has none: it is
        the chips on the card)."""
        from nexus.gui.widget_spec import OPTION_BAR, SPEC
        w, _stage = self._stage()
        d = w.dashboard
        d.set_editing(True)
        for kind in d.widgets:
            m = _more(self.win, kind)
            for key in OPTION_BAR:
                labels = [t for _v, t in SPEC[kind].options.get(key, ())]
                self.assertEqual([t for t in labels if t in m], labels, (kind, key))
            self.assertIn("Hide this widget", m)
            d.more_menu.close_popover()
        self.assertFalse(hasattr(d.widgets['pick'], 'btn_vibe'))

    def test_stage_background_skips_pinned_without_a_game(self):
        w, stage = self._stage()
        stage.art.games = []                                        # nothing shown
        w.dashboard._edit('stage', 'bg')
        self.assertEqual(self._stage_item()['bg'], 'gradient')
        self.assertNotIn('pin', self._stage_item())

    def test_stage_off_the_art_has_no_tint(self):
        w, stage = self._stage()
        tints = []
        stage.art.tint.connect(tints.append)
        w.dashboard._edit('stage', 'bg')                            # pinned: still the art
        w.dashboard._edit('stage', 'bg')                            # gradient
        self.assertIsNone(tints[-1])
        self.assertIsNone(stage.art._tint('/x.png'))

    def test_stage_facts_follow_the_background(self):
        w, stage = self._stage()
        art = stage.art
        facts = [art.facts.itemAt(i).widget() for i in range(art.facts.count())]
        facts = [f for f in facts if f is not None]
        self.assertTrue(facts)
        self.assertTrue(all(f.objectName() == "StageFact" for f in facts))
        self.assertTrue(all(f.height() == nx.scaled(24) or f.maximumHeight() == nx.scaled(24)
                            for f in facts))

    def test_clean_keeps_pad_focus_on_the_row(self):
        w, stage = self._stage()
        w.activateWindow()
        row = stage.row
        tile = row.tiles[1]
        tile.setFocus()
        QApplication.processEvents()
        if QApplication.focusWidget() is not tile:
            self.skipTest("offscreen gave no focus")
        tiles = [id(t) for t in row.tiles]
        w.dashboard._edit('stage', 'style')
        QApplication.processEvents()
        self.assertIs(row.parentWidget(), stage)
        self.assertIs(QApplication.focusWidget(), tile)
        self.assertEqual([id(t) for t in row.tiles], tiles)
        w.dashboard._edit('stage', 'style')
        QApplication.processEvents()
        self.assertIs(row.parentWidget(), stage.art)
        self.assertIs(QApplication.focusWidget(), tile)

    def test_pinned_art_ignores_the_row_but_not_a_running_game(self):
        w, stage = self._stage()
        art, row = stage.art, stage.row
        beta = w.game('steam-1')
        self.assertEqual(art.game['slug'], 'alpha')
        w.on_game_action('stage-pin', beta)                          # the ⋮ menu's Pin to Stage
        self.assertEqual((self._stage_item()['bg'], self._stage_item()['pin']),
                         ('pinned', 'steam-1'))
        self.assertEqual(art.game['slug'], 'steam-1')
        self.assertTrue(stage.pinned())
        self.assertEqual(art.kicker.text(), "PINNED  ·  CONTINUE PLAYING")
        self.assertEqual(stage.menu_stage(art.game), 'unpin')
        row.focused.emit(row.tiles[0])                               # alpha
        stage._follow(w.game('alpha'))
        self.assertEqual(art.game['slug'], 'steam-1')                # the row doesn't move it
        with mock.patch.object(w, 'run', lambda *a, **k: None):
            self._play(w, w.game('alpha'))
        self.assertEqual(art.game['slug'], 'alpha')                  # Now playing wins
        self.assertIn("NOW PLAYING", art.kicker.text())
        self.assertEqual(stage.menu_stage(art.game), 'pin')
        w._apply_running(set())
        w._mark_states()
        QApplication.processEvents()
        self.assertEqual(art.game['slug'], 'steam-1')                # pinned again
        w.on_game_action('stage-unpin', beta)
        self.assertEqual(self._stage_item()['bg'], 'art')
        self.assertNotIn('pin', self._stage_item())
        self.assertFalse(stage.pinned())
        self.assertNotIn("PINNED", art.kicker.text())

    def test_pinned_game_gone_follows_the_row_and_keeps_the_pin(self):
        w, stage = self._stage()
        stage.pin(w.game('steam-1'))
        w.on_game_action('hide', w.game('steam-1'))                 # out of Home's games
        QApplication.processEvents()
        w.dashboard.refresh(['stage'])
        self.assertEqual(self._stage_item()['pin'], 'steam-1')       # kept
        self.assertFalse(stage.pinned())
        self.assertNotIn("PINNED", stage.art.kicker.text())
        self.assertEqual(stage.menu_stage(stage.art.game), 'pin')

    def test_hiding_a_game_pokes_home_for_the_stats_widgets(self):
        """w-141: backlog, space and facts leave a hidden game out, so hiding asks again."""
        w, stage = self._stage()
        with mock.patch.object(w, '_poke_home') as poke:
            w.on_game_action('hide', w.game('steam-1'))
            poke.assert_called_with('library')
            poke.reset_mock()
            w.on_game_action('favorite', w.game('steam-1'))
            poke.assert_not_called()

    def test_stage_menu_offers_pin_only_on_art(self):
        w, stage = self._stage()
        seen = []
        with mock.patch.object(w, '_show_menu', lambda g, pos, stage=None: seen.append(stage)):
            stage.art.btn_more.click()
            w.dashboard._edit('stage', 'bg')                         # pinned
            stage.art.btn_more.click()
            w.dashboard._edit('stage', 'bg')                         # gradient
            stage.art.btn_more.click()
        self.assertEqual(seen, ['pin', 'unpin', None])

    def test_stage_pin_in_the_pad_sheet(self):
        w, stage = self._stage()
        w.input.mode = 'pad'
        try:
            stage.art.btn_more.click()
            QApplication.processEvents()
            rows = [b.text() for b in w.sheet.findChildren(QPushButton)
                    if b.objectName() == "SheetRow"]
            self.assertIn("Pin to Stage", rows)
            w.sheet.close_sheet()
        finally:
            w.input.mode = 'mouse'

    # ---- Pick for me, Your save (w-91) ----
    def _pick(self, vibe=None):
        w, stage = self._stage()
        if vibe:
            next(i for i in w.prefs.dashboard if i['id'] == 'pick')['vibe'] = vibe
            w.dashboard.refresh(['pick'])
        return w, stage, w.dashboard.widgets['pick']

    def test_pick_spins_onto_the_stage(self):
        """Spin puts a pick on the Stage with its kicker, the page at the top
        and Play focused; nothing launches; leaving Home ends it."""
        w, stage, pk = self._pick()
        w.activateWindow()
        art = stage.art
        self.assertEqual(pk.KIND, 'pick')
        self.assertEqual(pk.title_label.text(), "Pick for me")
        self.assertFalse(pk.isHidden())
        # Fake games, no facts: Any and Never played (Gamma) have games.
        self.assertEqual([b.property('vibe') for b in pk.group.buttons()], ['any', 'never'])
        self.assertTrue(pk.chip('any').isChecked())
        self.assertEqual(pk.note.text(), "From 3 games")
        self.assertEqual(pk.btn.text(), "Spin")
        self.assertEqual(art.game['slug'], 'alpha')
        pk.chip('never').click()
        self.assertEqual(next(i for i in w.prefs.dashboard if i['id'] == 'pick')['vibe'],
                         'never')
        self.assertEqual(pk.note.text(), "From 1 game never played")
        w.homeview.verticalScrollBar().setValue(w.homeview.verticalScrollBar().maximum())
        with mock.patch.object(w, 'on_game_action') as act:
            pk.btn.click()
            QApplication.processEvents()
        act.assert_not_called()                                    # it launches nothing
        self.assertEqual(stage.picked['slug'], 'gamma')
        self.assertEqual(art.game['slug'], 'gamma')
        self.assertEqual(art.kicker.text(), "PICKED FOR YOU  ·  NEVER PLAYED")
        self.assertIs(QApplication.focusWidget(), art.btn)           # Play is one press away
        self.assertEqual(w.homeview.verticalScrollBar().value(), 0)  # Motion off: at once
        self.assertEqual(pk.btn.text(), "Spin again")
        self.assertEqual(pk.note.text(), "On the Stage: Gamma")
        self.assertNotIn('pin', self._stage_item())                 # never writes a pin
        self.assertEqual(w._surprise_recent[-1], 'gamma')
        # A refresh keeps the pick (and the kicker)
        w._home_sig = None
        w.apply_filter()
        QApplication.processEvents()
        self.assertEqual(art.game['slug'], 'gamma')
        self.assertIn("PICKED FOR YOU", art.kicker.text())
        # Leaving Home ends it: the Stage is back on the last played
        w.go(w.LIBRARY)
        self.assertIsNone(stage.picked)
        w.go(w.HOME)
        QApplication.processEvents()
        self.assertEqual(art.game['slug'], 'alpha')
        self.assertNotIn("PICKED", art.kicker.text())
        self.assertEqual(pk.btn.text(), "Spin")

    def test_spin_again_never_repeats_the_stage_game(self):
        w, stage, pk = self._pick()
        seen = set()
        for _ in range(6):
            before = stage.art.game['slug']
            pk.btn.click()
            self.assertNotEqual(stage.art.game['slug'], before)
            seen.add(stage.art.game['slug'])
        self.assertLessEqual(seen, {'alpha', 'steam-1', 'gamma'})

    def test_pick_ends_when_the_row_moves_or_the_pick_starts(self):
        w, stage, pk = self._pick('never')
        pk.btn.click()
        self.assertEqual(stage.art.game['slug'], 'gamma')
        stage._follow(w.game('steam-1'))                            # the Continue row (Game art)
        self.assertIsNone(stage.picked)
        self.assertEqual(stage.art.game['slug'], 'steam-1')
        self.assertNotIn("PICKED", stage.art.kicker.text())
        self.assertEqual(pk.btn.text(), "Spin")
        pk.btn.click()
        self.assertEqual(stage.picked['slug'], 'gamma')
        with mock.patch.object(w, 'run', lambda *a, **k: None):
            self._play(w, w.game('gamma'))
        self.assertIsNone(stage.picked)                              # the pick started
        self.assertEqual(stage.art.game['slug'], 'gamma')
        self.assertIn("NOW PLAYING", stage.art.kicker.text())

    def test_spin_is_off_while_a_game_runs(self):
        w, stage, pk = self._pick()
        with mock.patch.object(w, 'run', lambda *a, **k: None):
            self._play(w, w.game('alpha'))
        w.dashboard.refresh(['pick'])
        self.assertFalse(pk.btn.isEnabled())
        self.assertEqual(pk.note.text(), "Spin is back when Alpha closes.")
        self.assertEqual(pk.btn.toolTip(), "Spin is back when Alpha closes.")
        w.spin('any')                                                # a running game still wins
        self.assertIsNone(stage.picked)
        self.assertEqual(stage.art.game['slug'], 'alpha')
        w._apply_running(set())
        w._mark_states()
        QApplication.processEvents()
        w.dashboard.refresh(['pick'])
        self.assertTrue(pk.btn.isEnabled())
        self.assertEqual(pk.note.text(), "From 3 games")

    def test_pick_over_a_pin_and_the_pin_back_after_leaving(self):
        w, stage, pk = self._pick('never')
        w.on_game_action('stage-pin', w.game('steam-1'))
        self.assertEqual(stage.art.game['slug'], 'steam-1')
        pk.btn.click()
        self.assertEqual(stage.art.game['slug'], 'gamma')            # the pick beats the pin
        self.assertEqual(stage.art.kicker.text(), "PICKED FOR YOU  ·  BETA STAYS PINNED")
        self.assertEqual(pk.note.text(),
                         "On the Stage: Gamma. Beta is back when you leave Home.")
        self.assertEqual(self._stage_item()['pin'], 'steam-1')       # the pin is untouched
        stage._follow(w.game('alpha'))                               # Pinned: the row can't move it
        self.assertEqual(stage.art.game['slug'], 'gamma')
        w.go(w.LIBRARY)
        self.assertEqual(stage.art.game['slug'], 'steam-1')
        self.assertTrue(stage.art.kicker.text().startswith("PINNED"))

    def test_spin_without_the_stage_opens_a_game_page(self):
        w, stage, pk = self._pick()
        w.dashboard._edit('stage', 'hide')
        self.assertTrue(pk.isVisible())
        pk.btn.click()
        QApplication.processEvents()
        self.assertIsNone(stage.picked)
        self.assertEqual(len(w.selected), 1)                         # Surprise me's game page
        self.assertTrue(w.details.isVisible())

    def test_pick_chips_keep_focus_on_a_refresh(self):
        w, stage, pk = self._pick()
        w.activateWindow()
        chip = pk.chip('never')
        chip.setFocus()
        QApplication.processEvents()
        w.dashboard.refresh()
        QApplication.processEvents()
        self.assertIs(pk.chip('never'), chip)                       # same vibes: same chips
        self.assertIs(QApplication.focusWidget(), chip)
        # Enter on a chip picks it (a button outside a dialog ignores Return)
        from PyQt6.QtGui import QKeyEvent
        from PyQt6.QtCore import QEvent
        pk.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Return,
                                   Qt.KeyboardModifier.NoModifier))
        self.assertEqual(pk.vibe, 'never')
        # Only Any left: no chip row
        w._on_library({'games': [g for g in fake_games() if g['slug'] != 'gamma'],
                       'disks': []}, '')
        QApplication.processEvents()
        self.assertTrue(pk.chips.isHidden())
        self.assertEqual(pk.vibe, 'any')                             # a vibe without games: Any
        # Nothing to pick: out of the layout
        w._on_library({'games': [], 'disks': []}, '')
        QApplication.processEvents()
        self.assertNotIn('pick', {k for k, *_ in nx.dash_pack(w.dashboard.items, 3,
                                                               w.dashboard._skip())})

    def test_your_save_follows_the_stage(self):
        w = self.win
        hist = {'by_game': {'alpha': {'sessions': 24}, 'steam-1': {'sessions': 1}}}
        unlocks = {'items': [{'title': 'Cash Flow', 'unlocked': True,
                              'time': time.time() - 3 * 86400}]}
        asked = []

        def cli(args, cb, *_a, **_k):
            asked.append(list(args))
            if args[0] == '--history':
                cb(hist, '')
            elif args[0] == '--achievements':
                cb(unlocks, '')
        p = patch_gui('cli_json', cli)
        p.start()
        self.addCleanup(p.stop)
        items = nx.dash_kind_defaults()
        for it in items:
            if it['id'] == 'save':
                it['hidden'] = False
            if it['id'] == 'stage':
                it['size'] = 'wide'
        w.prefs.dashboard = items
        w.resize(1366, 850)
        w.dashboard.refresh()
        QApplication.processEvents()
        d, stage, sv = w.dashboard, w.dashboard.stage, w.dashboard.widgets['save']
        self.assertEqual(d._cols, 3)
        self.assertTrue(sv.isVisible())
        def texts():
            QApplication.processEvents()          # rows added to a shown card show a pass later
            return [lb.text() for lb in sv.findChildren(QLabel) if lb.text() and lb.isVisible()]
        self.assertEqual(stage.art.game['slug'], 'alpha')
        self.assertIn("Alpha · 24 sessions", texts())
        self.assertIn("2.0 h", texts())
        # Beside a Wide Stage: top of the row, in the third column (w-154; the
        # evening to the Stage's bottom is HomeGrid's)
        d.layout().activate()
        self.assertEqual(sv.geometry().top(), stage.geometry().top())
        self.assertGreaterEqual(sv.geometry().left(), stage.geometry().right())
        self.assertFalse(d.grid.itemAt(0).alignment())
        stage._follow(w.game('steam-1'))                             # the row moved the stage
        self.assertIn("Beta · 1 session", texts())
        self.assertTrue(any(t.startswith("Last unlock: Cash Flow · 3 days ago")
                            for t in texts()))
        self.assertIn(['--achievements', '1', '--json'], asked)
        before = set(sv.findChildren(QLabel))
        d.refresh(['save'])                                           # nothing new: kept
        self.assertEqual(set(sv.findChildren(QLabel)), before)
        w.spin('never')                                               # follows a pick too
        self.assertIn("Nothing recorded for this game yet.", texts())
        self.assertIn("Gamma", texts())
        # Banner: the full-width Stage has nothing beside it
        d._edit('stage', 'size')
        self.assertEqual(self._stage_item()['size'], 'banner')
        self.assertEqual({p.id: p.span for p in d.placed}['stage'], 3)
        # Customise lists Your save under Add widgets when hidden, and Pick for me shows
        d._edit('save', 'hide')
        d.set_editing(True)
        self.assertFalse(d.gallery.tile('save').on_home)            # the gallery offers it (w-158)
        self.assertTrue(d.widgets['pick'].isVisible())
        d.set_editing(False)

    def test_week_style_button(self):
        w, _stage = self._stage()
        d = w.dashboard
        week = d.widgets['week']
        d.set_editing(True)
        m = _more(self.win, 'week')
        self.assertTrue(m["Bars"].isChecked())
        m["Number only"].click()
        self.assertEqual(next(i for i in d.items if i['id'] == 'week')['style'], 'number')
        self.assertEqual(week.options['style'], 'number')
        d.set_editing(False)

    def test_density_is_home_only(self):
        w, stage = self._stage()
        d = w.dashboard
        lib = w.home.lay.contentsMargins()
        lib_sp = w.home.lay.spacing()
        bar = d.layouts_bar
        self.assertFalse(bar.density_seg.isVisible())
        d.set_editing(True)
        d.panel.set_tab('layouts')
        self.assertTrue(bar.density_seg.isVisible())
        self.assertEqual(bar.density_seg.current(), 'comfortable')
        self.assertIn("Home only", bar.density_note.text())
        self.assertEqual((d.grid.horizontalSpacing(), d.grid.verticalSpacing()),
                         (nx.SP['4'], nx.SP['5']))
        bar.density_seg.item('compact').click()
        self.assertEqual(w.prefs.density, 'compact')
        self.assertEqual(bar.density_seg.current(), 'compact')
        self.assertEqual((d.grid.horizontalSpacing(), d.grid.verticalSpacing()),
                         (nx.SP['3'], nx.SP['3']))
        m = w.homeview.lay.contentsMargins()
        self.assertEqual((m.left(), m.top()), (nx.SP['4'], nx.SP['3']))
        a = stage.art.layout().contentsMargins()
        self.assertEqual((a.left(), a.top()), (nx.SP['8'], nx.SP['4']))
        self.assertEqual(stage.row.layout().contentsMargins().top(), nx.SP['2'])
        news = d.widgets['news'].layout().contentsMargins()
        self.assertEqual(news.left(), nx.SP['3'])
        self.assertEqual(w.home.lay.contentsMargins(), lib)          # the Library's shelves
        self.assertEqual(w.home.lay.spacing(), lib_sp)
        bar.density_seg.item('comfortable').click()
        self.assertEqual(w.prefs.density, 'comfortable')
        m = w.homeview.lay.contentsMargins()
        self.assertEqual((m.left(), m.top()), (nx.SP['5'], nx.SP['4']))
        self.assertEqual(stage.art.layout().contentsMargins().left(), 48)
        d.set_editing(False)
        self.assertFalse(bar.density_seg.isVisible())

    def test_artwork_page_round_trip(self):
        game = self.win._games[1]
        self.win.go(self.win.LIBRARY)
        self.win.on_game_action('artwork', game)
        self.assertEqual(self.win.current(), self.win.ARTWORK)
        self.assertIn(game['display_name'], self.win.artpage.title.text())
        self.win._escape()
        self.assertEqual(self.win.current(), self.win.LIBRARY)
        self.assertEqual(self.win.selected, [game['slug']])

    # ---- w-64: Theatre leaves the way it came ----
    def _pads(self, *names, virtual=()):
        """The window's (unopened) Gamepads with these pads open."""
        g = self.win.ctrl.pads
        g.pads = {i: (None, n, 'xbox') for i, n in enumerate(names)}
        g.virtual = set(virtual)

    def _auto_setup(self, on_pad=True):
        w = self.win
        w.prefs.controls = {**w.prefs.controls, 'theatre_on_pad': on_pad}
        toasts = []
        for p in (mock.patch.object(w, 'toast', lambda text, *a, **k: toasts.append(text)),
                  mock.patch.object(w, 'isActiveWindow', return_value=True)):
            p.start()
            self.addCleanup(p.stop)
        return w, toasts

    def test_theatre_start_rule(self):
        w = self.win

        def start(rule, mm=None, setup=False):
            w.set_theatre(False)
            w.prefs.controls = {**w.prefs.controls, 'theatre_start': rule}
            with mock.patch.object(w, '_screen_mm', return_value=mm), \
                    mock.patch.object(type(w), '_first_run', new_callable=mock.PropertyMock,
                                      return_value=setup):
                w.theatre_on_start()
            return w._theatre
        self.assertFalse(start('never', (1210, 680)))
        self.assertTrue(start('always'))
        self.assertFalse(w._theatre_auto)                    # the start rule never leaves
        self.assertTrue(start('tv', (1210, 680)))           # 55"
        self.assertFalse(start('tv', (531, 299)))           # 24"
        self.assertFalse(start('tv', (0, 0)))               # a projector: no size
        self.assertFalse(start('tv', None))
        self.assertFalse(start('tv', (6640, 3740)))         # 300": made up
        self.assertFalse(start('tv', (160, 90)))            # an aspect ratio, not a size
        self.assertFalse(start('always', setup=True))       # never during first-run setup
        self.assertFalse(start('tv', (1210, 680), setup=True))
        from nexus.gui.win_controller import screen_inches
        self.assertEqual(int(screen_inches(1210, 680)), 54)

    def test_pad_hotplug_enters_theatre(self):
        w, toasts = self._auto_setup(on_pad=False)
        self._pads('DualSense')
        w._pad_connected('DualSense', 'ps', 'g', True)      # the setting is off
        self.assertFalse(w._theatre)
        w.prefs.controls = {**w.prefs.controls, 'theatre_on_pad': True}
        w._pad_connected('DualSense', 'ps', 'g', False)     # listed at start, not plugged in
        self.assertFalse(w._theatre)
        w._playing.add('alpha')                             # a game is running
        w._pad_connected('DualSense', 'ps', 'g', True)
        self.assertFalse(w._theatre)
        w._playing.clear()
        w.confirm("Remove?", "Sure?", "Remove", lambda: None)     # a question is open
        w._pad_connected('DualSense', 'ps', 'g', True)
        self.assertFalse(w._theatre)
        w.modal.cancel(restore=False)
        toasts.clear()
        w._pad_connected('DualSense', 'ps', 'g', True)
        self.assertTrue(w._theatre and w._theatre_auto)
        self.assertEqual(toasts, ["Theatre mode. Start opens the menu, F11 leaves."])
        w.set_theatre(False)                                # by hand, the pad still on
        self.assertTrue(w._pad_suppressed)
        w._pad_connected('Xbox', 'xbox', 'h', True)         # a second pad: still not
        self.assertFalse(w._theatre)
        self._pads()
        w._pad_disconnected('DualSense')                    # the last one goes
        self.assertFalse(w._pad_suppressed)
        self._pads('DualSense')
        w._pad_connected('DualSense', 'ps', 'g', True)
        self.assertTrue(w._theatre)
        w.set_theatre(False)

    def test_pad_leave_way_it_came(self):
        w, toasts = self._auto_setup()
        self._pads('DualSense')
        w._pad_connected('DualSense', 'ps', 'g', True)
        self.assertTrue(w._theatre_auto)
        self._pads('Steam Virtual Gamepad', virtual={0})    # Steam's copy doesn't count
        w._pad_disconnected('DualSense')
        self.assertTrue(w._pad_leave_timer.isActive())
        self.assertEqual(w._pad_leave_timer.interval(), 10_000)
        self.assertTrue(w._theatre)
        self._pads('DualSense')                             # back inside the 10 s
        w._pad_connected('DualSense', 'ps', 'g', True)
        self.assertFalse(w._pad_leave_timer.isActive())
        self.assertTrue(w._theatre and w._theatre_auto)
        self._pads()
        w._pad_disconnected('DualSense')
        toasts.clear()
        w._pad_leave_timeout()                              # it didn't come back
        self.assertFalse(w._theatre)
        self.assertEqual(toasts, ["Controller disconnected, back to the desktop."])
        # The mouse was used since: Theatre stays, and says how to leave.
        self._pads('DualSense')
        w._pad_connected('DualSense', 'ps', 'g', True)
        w.input.set('mouse')
        self.assertFalse(w._theatre_auto)
        self._pads()
        toasts.clear()
        w._pad_disconnected('DualSense')
        self.assertFalse(w._pad_leave_timer.isActive())
        self.assertEqual(toasts, ["Controller disconnected. Reconnect it, or press F11 to "
                                  "leave Theatre."])
        w._pad_leave_timeout()                              # a stray timeout does nothing
        self.assertTrue(w._theatre)
        w.set_theatre(False)

    def test_hand_entered_theatre_never_auto_left(self):
        w, toasts = self._auto_setup()
        self._pads('DualSense')
        for enter in (lambda: w.set_theatre(True), lambda: w.handle_remote(['--theatre']),
                      lambda: w._pad_action('start')):
            enter()
            self.assertTrue(w._theatre)
            self._pads()
            w._pad_disconnected('DualSense')
            self.assertFalse(w._pad_leave_timer.isActive())
            self.assertTrue(w._theatre)
            self._pads('DualSense')
            w.set_theatre(False)
        # A pad brought Theatre; entering it again by hand makes it the user's.
        self._pads()
        w._pad_disconnected('DualSense')                    # clears the hand-leave suppression
        self._pads('DualSense')
        w._pad_connected('DualSense', 'ps', 'g', True)
        w.set_theatre(True)                                 # any hand entry claims it
        self.assertFalse(w._theatre_auto)
        w.set_theatre(False)

    def test_theatre_mode(self):
        w = self.win
        w.set_theatre(True)
        self.assertIs(w.shell.currentWidget(), w.theatre)
        self.assertTrue(w.hints.isVisible())
        self.assertIn('alpha', [t.game['slug'] for t in w.theatre.findChildren(nx.GameTile)])
        w._pad_action('page-next')
        self.assertEqual(w.theatre.tabs.current(), 'library')
        w.theatre.open_game(w._games[0])
        self.assertTrue(w.theatre.details.isVisible())
        w._escape()                                     # B: close the game page
        self.assertFalse(w.theatre.details.isVisible())
        w._escape()                                     # B: back to Home, still in Theatre
        self.assertEqual(w.theatre.tabs.current(), 'home')
        self.assertTrue(w._theatre)
        w._pad_action('start')                          # Start: the quick menu, not out
        self.assertTrue(w._theatre)
        self.assertTrue(w.quick.isVisible())
        w._escape()
        w._toggle_tv()                                  # F11 leaves
        self.assertIs(w.shell.currentWidget(), w.desk)
        w._pad_action('quick')                          # Guide on the desktop: into Theatre
        self.assertTrue(w._theatre)
        self.assertFalse(w.quick.isVisible())
        w.set_theatre(False)
        w._pad_action('start')                          # so does Start
        self.assertTrue(w._theatre)
        w.set_theatre(False)
        self.assertFalse(w.cursor_hider.hidden)

    def test_focus_ring_only_for_keyboard(self):
        from PyQt6.QtCore import QEvent, Qt
        from PyQt6.QtGui import QKeyEvent
        ring, btn = self.win.focus_ring, self.win.dashboard.stage.art.btn_details
        self.win.activateWindow()
        btn.setFocus()
        QApplication.processEvents()
        self.assertFalse(ring.isVisible())                  # mouse/programmatic: no ring
        QApplication.sendEvent(btn, QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Tab,
                                              Qt.KeyboardModifier.NoModifier))
        btn.setFocus()
        QApplication.processEvents()
        ring._focus_changed(None, btn)
        self.assertTrue(ring.keyboard)
        self.assertTrue(ring.isVisible())
        ring._anim.stop()                                   # skip the glide to it
        ring._track()
        self.assertGreater(ring._rect.width(), btn.width())  # drawn outside the control
        self.win.search.setFocus()
        ring._focus_changed(None, self.win.search)
        self.assertFalse(ring.isVisible())                  # text fields keep their own

    def test_no_inner_focus_boxes(self):
        import re
        css = nx.build_stylesheet()
        self.assertEqual(re.findall(r':focus\s*\{[^}]*border:\s*2px', css), [])

    def test_live_appearance(self):
        try:
            self.win.settings.appearance.load({'theme': 'slate', 'accent': 'foam'}, emit=True)
            self.win._flush_appearance()                 # skip the debounce
            self.assertEqual(self.win.prefs.appearance['theme'], 'slate')
            self.assertEqual(nx.P['accent'], nx.ACCENTS['foam'])
            self.assertIn(nx.ACCENTS['foam'], self.win.restyler.sheet('desk'))
        finally:
            self.win.set_appearance(dict(nx.APPEARANCE_DEFAULT))
        self.assertEqual(nx.P['accent'], nx.ACCENTS['iris'])

    def test_motion_applies_live_without_restyle(self):
        from unittest import mock
        from nexus.gui import motion
        from nexus.gui.theme import LOOK
        try:
            with mock.patch.object(self.win.restyler, 'restyle') as restyle, \
                    mock.patch.object(motion, 'MOTION', True):
                self.win.set_appearance({**self.win.prefs.appearance, 'motion': 'off'}, save=False)
                self.assertEqual(restyle.call_count, 0)
                self.assertEqual(LOOK['motion'], 'off')
                self.assertEqual(self.win.prefs.appearance['motion'], 'off')
                self.assertFalse(motion.on())
        finally:
            self.win.set_appearance(dict(nx.APPEARANCE_DEFAULT), save=False)
        self.assertEqual(LOOK['motion'], 'full')

    def test_appearance_rebuilds_home_once(self):
        from unittest import mock
        try:
            with mock.patch.object(self.win.dashboard, 'refresh',
                                   wraps=self.win.dashboard.refresh) as refresh:
                self.win.set_appearance({'theme': 'slate', 'accent': 'foam'}, save=False)
            self.assertEqual(refresh.call_count, 1)
        finally:
            self.win.set_appearance(dict(nx.APPEARANCE_DEFAULT), save=False)

    def test_settings_and_the_game_page_are_built_on_first_use(self):
        w = self.win
        self.assertFalse(w.page_built(w.SETTINGS))
        self.assertFalse(w.details._built)
        spot = w.pages[w.SETTINGS]
        w.go(w.SETTINGS)
        self.assertTrue(w.page_built(w.SETTINGS))
        self.assertIsInstance(w.pages[w.SETTINGS], nx.SettingsPage)
        self.assertIs(w.stack.currentWidget(), w.settings)
        self.assertEqual(w.current(), w.SETTINGS)
        self.assertEqual(w.stack.indexOf(spot), -1)          # the placeholder is gone
        self.assertEqual(w.settings.show_owned.isChecked(), w.prefs.show_owned)
        w.settings.show_owned.setChecked(not w.prefs.show_owned)   # wired to the window
        self.assertEqual(w.settings.show_owned.isChecked(), w.prefs.show_owned)
        w.go(w.LIBRARY)
        w.selected = ['alpha']
        w._sync_selection()
        self.assertTrue(w.details._built)
        self.assertEqual(w.details.name.text(), 'Alpha')

    def test_pointing_at_the_settings_icon_builds_it(self):
        from PyQt6.QtCore import QPointF
        from PyQt6.QtGui import QEnterEvent
        w = self.win
        b = w.icons[w.SETTINGS]
        QApplication.sendEvent(b, QEnterEvent(QPointF(5, 5), QPointF(5, 5), QPointF(5, 5)))
        self.assertTrue(w.page_built(w.SETTINGS))
        self.assertNotEqual(w.current(), w.SETTINGS)

    def test_title_bar_follows_the_theme(self):
        """Light themes get a light title bar, dark ones a dark one, again on
        every change (Windows; nexus.platform does the DWM part)."""
        from nexus import platform
        calls = []
        try:
            with mock.patch.object(platform, 'TITLE_BAR_COLORS', True), \
                    mock.patch.object(platform, 'style_title_bar',
                                      lambda *a: calls.append(a) or True):
                self.win.set_appearance({**nx.APPEARANCE_DEFAULT, 'theme': 'dawn'})
                self.win.set_appearance({**nx.APPEARANCE_DEFAULT, 'theme': 'midnight'})
        finally:
            self.win.set_appearance(dict(nx.APPEARANCE_DEFAULT))
        self.assertEqual([(c[1], c[4]) for c in calls],
                         [(nx.THEMES['dawn'][1]['base'], False),
                          (nx.THEMES['midnight'][1]['base'], True)])
        self.assertEqual(calls[0][0], int(self.win.winId()))

    def test_toasts_stack_without_squashing(self):
        w = self.win
        w.toast("Elden Ring is installed and ready to play.", 'success', None, 0)
        w.toast("Couldn't install Ratchet & Clank — setup exited with code 2", 'error',
                [("Verify & retry", lambda: None)])
        QApplication.processEvents()
        host = w.toasts
        toasts = [host.lay.itemAt(i).widget() for i in range(host.lay.count())]
        self.assertEqual(len(toasts), 2)
        for t in toasts:            # each as tall as it wants, not squeezed into one slot
            self.assertGreaterEqual(t.height(), t.minimumSizeHint().height())
        self.assertGreaterEqual(host.height(), sum(t.height() for t in toasts))
        buttons = [b.text() for b in toasts[1].findChildren(QPushButton)]
        self.assertIn("Verify && retry", buttons)       # "&&" draws one "&"

    def test_gear_opens_the_overview_and_go_keeps_the_category(self):
        """w-76: the gear and Ctrl+, open Overview; Back, Forward and Fix it
        (a plain go) find Settings where it was; links land on their row."""
        w = self.win
        st = w.settings
        w._open_settings('alerts')
        w.go(w.HOME)
        w.go(w.SETTINGS)
        self.assertEqual(st.current_category(), 'alerts')
        w.icons[w.SETTINGS].click()
        self.assertEqual(st.current_category(), 'overview')
        self.assertFalse(st.overview.isHidden())
        self.assertTrue(st.nav_btns['overview'].isChecked())
        w.downloads.open_settings.emit()                # Downloads' "set up a client"
        self.assertEqual(st.current_category(), 'installing')
        w.artpage.open_settings.emit()                  # the art picker's "set a key"
        self.assertEqual(st.current_category(), 'accounts')
        w.go(w.HOME)

    def test_ampersands_show_as_ampersands(self):
        w = self.win
        link = next(b for b in w.settings.overview.findChildren(QPushButton)
                    if b.text().startswith("Back up"))
        self.assertEqual(link.text(), "Back up && move")
        nav = w.settings.nav_btns['accounts']
        w.settings._set_compact(True)
        self.assertEqual(nav.text(), "")
        w.settings._set_compact(False)              # the rail gives the names back
        self.assertEqual(nav.text(), "Accounts and keys")
        w._create_collection('Fast & Loud', 'alpha')
        self.assertEqual(self.facet('yours', 'col:Fast & Loud').text(), "Fast && Loud  1")
        w.prefs.collections = {}
        w._collections_changed()

    def test_filter_popover_fits_when_narrow(self):
        """The Filter panel stays inside a narrow window (a 1366x768 laptop at
        150 %, the game panel open), and the header keeps Installed /
        Everything whole."""
        w = self.win
        w.go(w.LIBRARY)
        w.prefs.show_owned = True
        w.own_seg.setVisible(True)
        w._tile_activated(w._games[0])                  # the panel takes its share
        for width in (1900, 760):
            w.resize(width, 600)
            QApplication.processEvents()
            w.btn_filter.click()
            QApplication.processEvents()
            pop = w.filter_pop
            self.assertTrue(pop.isVisible(), width)
            card = pop.card.geometry()
            self.assertTrue(pop.rect().contains(card), (width, card))
            self.assertGreaterEqual(w.own_seg.width(), w.own_seg.sizeHint().width(), width)
            w.btn_filter.click()                       # the button closes it again
            self.assertFalse(pop.isVisible())
        # What had no room is in ⋮ instead; nothing left is squashed.
        bar = w._lib_bar
        for i in range(bar.row.count()):
            x = bar.row.itemAt(i).widget()
            if x is not None and not x.isHidden() and x is not w.btn_lib_menu:
                self.assertGreaterEqual(x.width(), x.minimumSizeHint().width(), x)
        w.set_view('grid', save=False)
        w.input.mode = 'pad'
        got = []
        with mock.patch.object(w.sheet, 'choose', lambda title, items, *a, **k:
                               got.append([t for t, *_ in items])):
            w._library_menu()
        w.input.mode = 'mouse'
        self.assertEqual(any(t.startswith("Sort: ") for t in got[0]), w.sort.isHidden())
        self.assertTrue(w.sort.isHidden())
        w.resize(1900, 850)
        QApplication.processEvents()
        self.assertFalse(w.sort.isHidden())

    def test_launch_state_and_handoff(self):
        from unittest import mock
        w = self.win
        g = w._games[1]
        runs = []
        with mock.patch.object(winfocus, 'available', lambda: False), \
                mock.patch.object(winfocus, 'windows', lambda: []), \
                mock.patch.object(w, 'run', lambda *a, **k: runs.append(a)):
            w.on_game_action('launch', g)
            self.assertEqual(len(runs), 1)
            self.assertTrue(g['launching'])
            self.assertEqual(nx.play_label(g), "Starting…")
            self.assertFalse(nx.play_enabled(g))
            w.on_game_action('launch', g)                     # no second copy
            self.assertEqual(len(runs), 1)
            w._apply_running({g['slug']})
            self.assertTrue(g['playing'])
            self.assertFalse(g['launching'])
            self.assertEqual(nx.play_label(g), "Playing")
            w._apply_running(set())                           # the game closed
            self.assertFalse(g['playing'])
            self.assertEqual(nx.play_label(g), "Play")

    def test_handoff_focuses_the_game_window_and_back(self):
        from unittest import mock
        w = self.win
        g = w._games[1]
        focused = []
        before = [{'id': 1, 'app_id': 'nexus'}]
        after = before + [{'id': 9, 'app_id': f"steam_app_{g['appid']}"}]
        wins = [before]
        import threading
        from PyQt6.QtCore import QThreadPool
        gui_thread = []

        def windows():
            gui_thread.append(threading.current_thread() is threading.main_thread())
            return wins[0]

        def settle():
            for _ in range(2):                                # niri is asked off-thread
                QThreadPool.globalInstance().waitForDone(2000)
                QApplication.processEvents()
        with mock.patch.object(winfocus, 'available', lambda: True), \
                mock.patch.object(winfocus, 'windows', windows), \
                mock.patch.object(winfocus, 'focus', lambda i: focused.append(i) or True), \
                mock.patch.object(w, 'run', lambda *a, **k: None):
            w.on_game_action('launch', g)
            settle()                                          # the "before" snapshot
            wins[0] = after
            w._handoff_tick()
            settle()
            self.assertEqual(focused, [9])                    # the game's window
            w._apply_running({g['slug']})
            w._apply_running(set())
            settle()
            self.assertEqual(focused, [9, 1])                 # and back to Nexus
        self.assertTrue(gui_thread)
        self.assertNotIn(True, gui_thread)                    # never on the GUI thread

    def test_tile_focus_shows_no_overlay_buttons(self):
        t = next(iter(self.win.homeview.tiles.values()))[0]
        self.win.activateWindow()
        t.setFocus()
        QApplication.processEvents()
        self.assertFalse(t.btn_play.isVisible())
        self.assertFalse(t.btn_more.isVisible())

    @linux_features
    def test_details_sections(self):
        d = self.win.details
        self.win._tile_activated(self.win._games[0])           # a repack
        QApplication.processEvents()
        self.assertFalse(d.sec_launch.isHidden())
        self.assertFalse(d.sec_launch.is_open)
        d.open_section('launch')
        self.assertTrue(d.sec_launch.is_open)
        self.assertEqual(d.current_tab(), 'manage')            # sections live in Manage (w-54)
        d.sec_launch.set_open(False)
        self.assertTrue(d.facts_line.text().startswith("2.0 h played"))
        self.win._tile_activated(self.win._games[1])           # a Steam game
        QApplication.processEvents()
        self.assertTrue(d.sec_launch.isHidden())               # Steam owns its settings
        self.assertEqual(d.current_tab(), 'overview')          # a new game starts there
        self.win._rename_selected()                            # F2: on a Steam game, nothing
        self.assertEqual(d.current_tab(), 'overview')
        self.win._tile_activated(self.win._games[0])
        QApplication.processEvents()
        self.win._rename_selected()                            # F2: Manage / Game and files
        self.assertEqual(d.current_tab(), 'manage')
        self.assertTrue(d.sec_files.is_open)
        d.sec_files.set_open(False)

    def test_theatre_game_page_keeps_focus(self):
        from PyQt6.QtCore import QEvent, Qt
        from PyQt6.QtGui import QKeyEvent
        w = self.win
        w.set_theatre(True)
        w.activateWindow()
        w.theatre.cycle_tab(1)                        # Library grid behind the overlay
        QApplication.processEvents()
        w.theatre.open_game(w._games[0])
        QApplication.processEvents()
        d = w.theatre.details
        d.btn_fav.setFocus()
        for key in (Qt.Key.Key_Right, Qt.Key.Key_Up, Qt.Key.Key_Left, Qt.Key.Key_Right,
                    Qt.Key.Key_Right, Qt.Key.Key_Down, Qt.Key.Key_Down, Qt.Key.Key_Right):
            QApplication.sendEvent(QApplication.focusWidget(),
                                   QKeyEvent(QEvent.Type.KeyPress, key,
                                             Qt.KeyboardModifier.NoModifier))
            QApplication.processEvents()
            self.assertTrue(d.isAncestorOf(QApplication.focusWidget()),
                            QApplication.focusWidget())
        self.assertTrue(d.expanded())                     # Down went into the drawer
        # From the tabs (where the last Down lands depends on what has loaded).
        d.drawer.tabs.item(d.drawer.tabs.current()).setFocus()
        QApplication.processEvents()
        QApplication.sendEvent(QApplication.focusWidget(),
                               QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Up,
                                         Qt.KeyboardModifier.NoModifier))
        QApplication.processEvents()
        self.assertIs(QApplication.focusWidget(), d.band_play)     # Play, one Up away
        w.theatre.close_game()
        self.assertTrue(w.theatre.pages.isEnabled())
        w.set_theatre(False)

    def test_click_opens_card_no_play_overlay(self):
        t = next(iter(self.win.homeview.tiles.values()))[0]
        t._sync_buttons()
        self.assertFalse(t.btn_play.isVisible())
        doubled = []
        t.double.connect(doubled.append)
        from unittest import mock
        from PyQt6.QtCore import QEvent, QPointF, Qt
        from PyQt6.QtGui import QMouseEvent
        ev = QMouseEvent(QEvent.Type.MouseButtonDblClick, QPointF(10, 10), QPointF(10, 10),
                         Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton,
                         Qt.KeyboardModifier.NoModifier)
        w = self.win
        acts = []
        with mock.patch.object(w, 'on_game_action', lambda a, g: acts.append(a)):
            QApplication.sendEvent(t, ev)
            self.assertEqual(len(doubled), 1)
            self.assertEqual(acts, ['launch'])           # Settings → Controls: plays
            w.prefs.controls['double_click'] = 'details'
            QApplication.sendEvent(t, ev)
            self.assertEqual(acts, ['launch'])           # …or just opens the page
            self.assertEqual(w.selected, [t.game['slug']])
            w.prefs.controls['double_click'] = 'play'

    def test_no_stray_windows(self):
        """Nothing but the main window may become visible as its own window: a
        widget shown before it has a parent pops up as a separate (black,
        under niri) window — that happened with an orphan label on every
        tile click."""
        w = self.win
        # Other tests leave their own top-level test widgets around; only
        # windows that appear during this test count.
        # (keep refs for stable identity; a hidden one that becomes visible —
        # like the orphan label, created hidden with the window — counts too)
        before = [x for x in QApplication.topLevelWidgets() if x.isVisible()]

        def strays():
            return [(type(x).__name__, x.objectName(), [c.text() for c in
                                                       x.findChildren(QLabel)][:3])
                    for x in QApplication.topLevelWidgets()
                    if x.isVisible() and x is not w and not any(x is b for b in before)
                    and not isinstance(x, (QMenu,)) and x.windowType() not in (
                        Qt.WindowType.ToolTip, Qt.WindowType.Popup)]
        for g in w._games:
            g['proton'] = 'proton-test'          # the orphan label only showed with one
            g['launch_options'] = 'X=1 %command%'
            w._tile_activated(g)
            QApplication.processEvents()
            for key in ('launch', 'files', 'tune', 'log'):
                w.details.open_section(key)
            QApplication.processEvents()
        w.go(w.LIBRARY)
        for v in ('home', 'grid', 'list'):
            w.set_view(v, save=False)
            QApplication.processEvents()
        for page in w.pages:
            w.go(page)
            QApplication.processEvents()
        w.dashboard.set_editing(True)
        w.dashboard.set_editing(False)
        w.set_theatre(True)
        w.theatre.open_game(w._games[0])
        QApplication.processEvents()
        w.set_theatre(False)
        QApplication.processEvents()
        self.assertEqual(strays(), [])

    def test_no_transient_windows(self):
        """Stricter than test_no_stray_windows: also catches a widget that is
        shown parentless for an instant and reparented on the next line (each
        one is a real window on Wayland, which niri maps and unmaps)."""
        from PyQt6.QtCore import QEvent, QObject

        class Spy(QObject):
            def __init__(self):
                super().__init__()
                self.seen, self.main = [], None

            def eventFilter(self, obj, ev):
                if ev.type() == QEvent.Type.Show and isinstance(obj, QWidget) \
                        and obj.isWindow() and obj is not self.main \
                        and not isinstance(obj, QMenu) and obj.windowType() not in (
                            Qt.WindowType.ToolTip, Qt.WindowType.Popup):
                    self.seen.append(f"{type(obj).__name__}:{obj.objectName()}:"
                                     f"{getattr(obj, 'text', lambda: '')()!s:.30}")
                return False
        spy = Spy()
        app = QApplication.instance()
        app.installEventFilter(spy)
        try:
            w = nx.MainWindow()
            spy.main = w
            w.resize(1300, 850)
            w.show()
            w._on_library({'games': fake_games(), 'disks': []}, '')
            w.set_appearance({**w.prefs.appearance, **nx.PRESETS['festive'][1]}, save=False)
            QApplication.processEvents()                       # snowfall on (w-177)
            QApplication.processEvents()
            w.on_game_action('favorite', w._games[0])
            w._tile_activated(w._games[0])
            w.details._fill_tips({'recipes': [
                {'name': f'r{i}', 'launch_options': 'X=1 %command%'} for i in range(7)]})
            w.confirm("Delete it?", "It can't be undone.", "Delete", lambda: None)   # w-66
            w.ask_collection_name("New collection", "x", lambda n, look: None)  # replaces it
            w.modal.cancel()
            # w-67: the shelf, collection and Export modals.
            w.go(w.LIBRARY)
            w.set_view('home', save=False)
            QApplication.processEvents()
            w._new_shelf()
            form = next(f for f in w.modal.findChildren(ShelfForm) if not f.isHidden())
            form.btn_add.click()
            form.templates['never'].click()
            w.modal.primary.click()
            w._edit_shelf(w.prefs.user_shelves()[-1]['id'])
            w.modal.cancel()
            w.settings._export()
            w.modal.cancel()
            w.set_theatre(True)
            w.theatre.open_game(w._games[0])
            w.toggle_quick()
            w.confirm("Quit it?", "Unsaved work is lost.", "Quit", lambda: None)
            w.ask_collection_name("New collection", "x", lambda n, look: None)
            w.theatre_modal.cancel()
            w._new_shelf()
            w.theatre_modal.cancel()
            w.set_appearance({**w.prefs.appearance, 'snow': False}, save=False)
            w.set_appearance({**w.prefs.appearance, 'snow': True}, save=False)
            w.set_theatre(False)
            QApplication.processEvents()
            with patch_gui('cli_json', fake_report_cli()):      # w-77: checkboxes, rows
                w.open_report(CRASH_ID)
                QApplication.processEvents()
                w.report._rows[1].button.click()
                w.report._checks['proton_log'].setChecked(True)
                w.report._refresh_preview()
                w.report.pick.setCurrentIndex(1)
                w.report._picked()
                QApplication.processEvents()
            with patch_gui('cli_json', lambda *a, **k: None):      # w-104: Setup's late rows
                w.open_setup()
                QApplication.processEvents()
                w.setup.set_found({'steam': 2})
                w.setup.set_facts({'default_base': '/g', 'needs': [], 'repacks_was': True,
                                   'torrent': None, 'drives': [
                                       {'id': 'timeout:/n', 'path': '/n', 'free': None,
                                        'total': None, 'folder': '/n', 'default': False,
                                        'steam_games': 0, 'warnings': []}]}, '')
                for i in range(4):
                    w.setup.show_step(i)
                    QApplication.processEvents()
                w.setup.services[1].fields[0].setText('bad')
                QApplication.processEvents()
                w.go(w.HOME)
            # w-158: Customise's gallery renders every preview offscreen
            w.dashboard.set_editing(True)
            QApplication.processEvents()
            w.dashboard.gallery.cache.flush()
            QApplication.processEvents()
            w.dashboard.gallery.tile('heatmap').face.click()
            w.dashboard.set_editing(False)
            QApplication.processEvents()
            w.jobs.jobs.clear()
            w.close()
            w.deleteLater()
            flush_deletes()
        finally:
            app.removeEventFilter(spy)
        self.assertEqual(spy.seen, [])


    # ---- bug reports (w-77) ----
    def test_crash_toast_has_report(self):
        """An exception escaping a slot keeps a crash file (page and recent
        log with it) and the toast offers Report next to Details; no stderr
        (the frozen Windows GUI) is not a problem."""
        import sys
        from nexus.report import crash
        w = self.win
        toasts, opened = [], []
        saved = sys.excepthook
        self.addCleanup(setattr, sys, 'excepthook', saved)
        w.activity._debug_append(None, "first line\nsecond line\n")
        with mock.patch.object(crash, 'record', return_value=CRASH_ID) as rec, \
                mock.patch.object(w, 'toast', lambda text, kind, act=None, t=0:
                                  toasts.append((text, act))), \
                mock.patch.object(w, 'open_report', lambda cid=None: opened.append(cid)), \
                mock.patch.object(sys, 'stderr', None):
            nx.install_excepthook(w)
            try:
                raise ValueError("boom")
            except ValueError as e:
                sys.excepthook(type(e), e, e.__traceback__)
            toasts[0][1][1][1]()                                # Report
        kind, exc = rec.call_args.args
        self.assertEqual((kind, type(exc)), ('gui-exception', ValueError))
        self.assertEqual(rec.call_args.kwargs['page'], 'home')
        self.assertEqual(rec.call_args.kwargs['log'][-2:], ['first line', 'second line'])
        text, actions = toasts[0]
        self.assertIn("boom", text)
        self.assertEqual([a[0] for a in actions], ["Details", "Report"])
        self.assertEqual(opened, [CRASH_ID])
        # No crash file could be written: no Report button.
        toasts.clear()
        with mock.patch.object(crash, 'record', return_value=None), \
                mock.patch.object(w, 'toast', lambda text, kind, act=None, t=0:
                                  toasts.append((text, act))):
            sys.excepthook(KeyError, KeyError('x'), None)
        self.assertEqual([a[0] for a in toasts[0][1]], ["Details"])

    def test_no_python_qt_message_handler(self):
        # A Python message handler deadlocks: Qt's PipeWire thread logs while
        # holding the loop lock the UI thread waits on with the GIL held.
        from pathlib import Path
        src = Path(nx.app.__file__).read_text(encoding='utf-8')
        self.assertNotIn('qInstallMessageHandler(', src)

    def test_recent_debug_tail(self):
        a = self.win.activity
        for i in range(30):
            a._debug_append(None, f"held {i}\n")
        a.show_debug(True)                                     # into the console
        a._debug_append(None, "after 1\nafter 2\n")
        tail = a.recent_debug(5)
        self.assertEqual(tail, ['held 27', 'held 28', 'held 29', 'after 1', 'after 2'])

    def test_report_page_send_anonymously(self):
        """Send anonymously posts the same selection plus the contact; it is
        greyed with the reason when the relay is off, hidden when turned off
        in config.toml."""
        w = self.win
        calls = []
        with patch_gui('cli_json', fake_report_cli(None, calls)):
            w.open_report(CRASH_ID)
            QApplication.processEvents()
            page = w.report
            self.assertTrue(page.btn_send.isEnabled())
            self.assertFalse(page.mention.isEnabled())
            page.contact.setText('@some-user')
            page.mention.setChecked(True)
            page.btn_send.click()
            QApplication.processEvents()
        sent = next(c for c in calls if c[0] == '--report-send')
        self.assertEqual(sent[1], 'abcdef012345')
        self.assertIn('--contact', sent)
        self.assertEqual(sent[sent.index('--contact') + 1], 'some-user')
        self.assertIn('--mention-me', sent)
        self.assertIn('private inbox', page.status.text())
        page.contact.setText('bad name!')                  # refused by the validator
        self.assertEqual(page.contact_args(), [])
        off = {'enabled': False, 'mode': 'off', 'reason': 'Paused for now.',
               'url': 'https://relay.invalid'}
        with patch_gui('cli_json', fake_report_cli(None, None, relay=off)):
            page.reload()
            QApplication.processEvents()
            self.assertFalse(page.btn_send.isHidden())
            self.assertFalse(page.btn_send.isEnabled())
            self.assertEqual(page.btn_send.toolTip(), 'Paused for now.')
        cfg_off = {'enabled': False, 'off': True, 'reason': 'Turned off in config.toml'}
        with patch_gui('cli_json', fake_report_cli(None, None, relay=cfg_off)):
            page.reload()
            QApplication.processEvents()
            self.assertTrue(page.btn_send.isHidden())

    def test_report_page_lists_sent_and_similar(self):
        """w-79: Your reports lists what was sent with its state, Remove asks
        the CLI, and a draft matching a public issue says so."""
        w = self.win
        calls = []
        sent = [{'id': 'a1b2c3d4e5f6', 'at': '2026-11-05T12:00:00Z', 'kind': 'gui-exception',
                 'title': '[crash] KeyError in library', 'state': 'fixed',
                 'url': 'https://github.com/o/r/issues/123', 'text': '#123 fixed in 0.5.4'},
                {'id': 'old-20261101', 'at': '2026-11-01T09:00:00Z', 'kind': 'user-report',
                 'title': '', 'state': None, 'url': None, 'text': 'Sent, status unknown'}]
        match = {'state': 'fixed', 'issue': 123, 'url': 'https://github.com/o/r/issues/123',
                 'fixed_in': '0.5.4'}
        with patch_gui('cli_json', fake_report_cli(None, calls, sent=sent, similar=match)):
            w.open_report(CRASH_ID)
            QApplication.processEvents()
            page = w.report
            self.assertFalse(page.sent.isHidden())
            self.assertEqual(page.sent.summary.text(), '2 · 1 fixed')
            texts = [lb.text() for lb in page.sent.body.findChildren(QLabel)]
            self.assertIn('#123 fixed in 0.5.4', texts)
            self.assertIn('Sent, status unknown', texts)
            self.assertIn(['--report-similar', 'abcdef012345', '--json'], calls)
            self.assertFalse(page.similar.isHidden())
            self.assertIn('#123, fixed in 0.5.4', page.similar_text.text())
            rm = [b for b in page.sent.body.findChildren(QPushButton) if b.text() == 'Remove']
            rm[1].click()
            QApplication.processEvents()
        self.assertIn(['--report-sent-remove', 'old-20261101', '--json'], calls)
        with patch_gui('cli_json', fake_report_cli(None, None, sent=[], similar=None)):
            page.reload()
            QApplication.processEvents()
            self.assertTrue(page.sent.isHidden())
            self.assertTrue(page.similar.isHidden())

    def test_daily_check_refreshes_reports(self):
        w = self.win
        calls = []

        def cli(args, cb, *_a, **_k):
            calls.append(list(args))
            cb({'checked': 1} if args[0] == '--report-refresh' else {'reports': []}, '')
        with patch_gui('cli_json', cli), \
                patch_gui('in_thread', lambda fn, cb, *_a, **_k: cb(None, None)):
            w.report._loaded = True
            w._check_update()
            QApplication.processEvents()
        self.assertIn(['--report-refresh', '--json'], calls)
        self.assertIn(['--report-sent', '--json'], calls)

    def test_report_page_long_body_copies(self):
        """A report past the link limit: Open on GitHub copies the body,
        says so, and still opens the (short) prefilled form."""
        from nexus import platform
        w = self.win
        calls, toasts = [], []
        w.report.toast.connect(lambda text, kind: toasts.append((text, kind)))
        with patch_gui('cli_json', fake_report_cli('LONG BODY', calls)), \
                mock.patch.object(platform, 'open_url', return_value=True) as op:
            w.open_report(CRASH_ID)
            QApplication.processEvents()
            page = w.report
            self.assertTrue(w._showing(w.REPORT))
            self.assertEqual(page.pick.currentData(), CRASH_ID)
            self.assertIn(['--report-collect', '--json', '--crash', CRASH_ID], calls)
            # Proton log off by default, with its hint for a game failure;
            # App can't be unticked.
            self.assertFalse(page._checks['proton_log'].isChecked())
            self.assertFalse(page._checks['app'].isEnabled())
            hints = [lab.text() for lab in page.findChildren(QLabel)
                     if lab.objectName() == 'ReportHint']
            self.assertEqual(hints, [nx.report_page.PROTON_HINT])
            self.assertTrue(page._rows[4].isHidden())
            page.btn_github.click()
        self.assertEqual(QApplication.clipboard().text(), 'LONG BODY')
        op.assert_called_once_with('https://github.com/o/r/issues/new?template=bug.yml')
        self.assertTrue(any('clipboard' in t for t, _k in toasts))
        self.assertIn('clipboard', page.status.text())

    def test_report_choices_reach_the_cli(self):
        """Ticks, removed lines and the description become CLI options; the
        preview waits 300 ms after the last change; Forget dismisses."""
        w = self.win
        calls = []
        with patch_gui('cli_json', fake_report_cli(None, calls)):
            w.open_report()
            QApplication.processEvents()
            page = w.report
            page._checks['proton_log'].setChecked(True)
            page._checks['system'].setChecked(False)
            page._rows[2].button.click()
            self.assertEqual(page._rows[2].button.text(), "Undo")
            page.describe.setPlainText("-it broke")
            self.assertTrue(page._timer.isActive())
            self.assertEqual(page._timer.interval(), 300)
            n = len(calls)
            page._timer.timeout.emit()
            self.assertEqual(calls[n], ['--report-preview', 'abcdef012345', '--exclude=system',
                                        '--remove-line=2', '--describe=-it broke', '--json'])
            self.assertTrue(page._rows[3].isHidden())
            self.assertFalse(page._rows[4].isHidden())
            page.btn_copy.click()
            self.assertEqual(QApplication.clipboard().text(), '[crash] KeyError\n\nBODY')
            gone = []
            page.dismissed.connect(gone.append)
            page.btn_forget.click()
        self.assertIn(['--report-dismiss', CRASH_ID, '--json'], calls)
        self.assertEqual(gone, [CRASH_ID])

    def test_report_entry_points(self):
        """The palette's Report a problem, a failed job's Report (CLI internal
        error only), and the start-up check: other kinds toast once."""
        w = self.win
        keys = [e.key for e in nx.page_entries(w)]
        self.assertIn('cmd:report', keys)
        job = nx.Job(['--x'], "Doing x", None, 'task', '')
        job.log = ['nexus-cli: internal error — KeyError: 1']
        self.assertEqual([a[0] for a in w._failure_actions(job, "Show log")],
                         ["Show log", "Report"])
        job.log = ['plain failure']
        self.assertEqual(w._failure_actions(job, "Show log")[0], "Show log")
        toasts = []
        with patch_gui('cli_json', fake_report_cli()), \
                mock.patch.object(w, 'toast', lambda text, kind, act=None, t=0:
                                  toasts.append((text, [a[0] for a in act or []]))):
            w._check_reports()
        self.assertEqual(toasts, [("Nexus kept a report of an error (KeyError).",
                                   ["Report"])])
        self.assertIsNone(w._native_crash)
        native = {'id': CRASH_ID, 'kind': 'native-crash', 'type': 'Segmentation fault'}
        with mock.patch.object(w, 'toast') as t:
            w._reports_pending({'reports': [native]}, '')
        t.assert_not_called()
        self.assertEqual(w._native_crash, native)
        st = nx.SystemWidget.status(None, w)
        self.assertEqual((st['attention']['key'], st['attention']['crash']), ('report', CRASH_ID))
        w._report_dismissed(CRASH_ID)
        self.assertIsNone(w._native_crash)

    def _key(self, w, key):
        from PyQt6.QtCore import QEvent
        from PyQt6.QtGui import QKeyEvent
        QApplication.sendEvent(w, QKeyEvent(QEvent.Type.KeyPress, key,
                                            Qt.KeyboardModifier.NoModifier))
        QApplication.processEvents()

    # ---- the in-window modal (w-66) ----
    def test_confirm_is_an_in_window_modal(self):
        """confirm() is a child overlay of the desk, never a window: a danger
        question starts on Cancel, the primary runs once it has closed, and a
        second question replaces the first. The palette closes for it and
        can't open over it."""
        w = self.win
        w.activateWindow()
        QApplication.processEvents()
        m, ran = w.modal, []
        w._focus_search()
        w.confirm("Delete this?", "It can't be undone.", "Delete", lambda: ran.append(1))
        self.assertTrue(m.isVisible())
        self.assertFalse(m.isWindow())
        self.assertIs(m.parentWidget(), w.desk)
        self.assertIs(w.nav_scope(), m)
        self.assertEqual(m.title.text(), "Delete this?")
        self.assertEqual(m.primary.objectName(), "DangerSolid")
        self.assertIs(QApplication.focusWidget(), m.btn_cancel)
        self.assertIs(w.default_focus(), m.btn_cancel)
        self.assertTrue(m.card.geometry().width() <= 440)
        w.open_palette()
        self.assertFalse(w.palette.isVisible())               # the question first
        keys = {k.key().toString(): k for k in w.findChildren(QShortcut)}
        page = w.current()
        keys['Ctrl+,'].activated.emit()                       # no shortcut behind it
        self.assertEqual(w.current(), page)
        self.assertTrue(m.isVisible())
        w.confirm("Second?", "Another one.", "Yes", lambda: ran.append(2), danger=False)
        self.assertEqual(m.title.text(), "Second?")           # replaced: the first is dropped
        self.assertEqual(m.primary.objectName(), "Primary")
        self.assertIs(QApplication.focusWidget(), m.primary)
        m.primary.click()
        self.assertEqual(ran, [2])
        self.assertFalse(m.isVisible())
        self.assertIs(QApplication.focusWidget(), w.search)   # back where it was
        w.open_palette()
        self.assertTrue(w.palette.isVisible())
        w.confirm("Delete this?", "It can't be undone.", "Delete", lambda: ran.append(1))
        self.assertFalse(w.palette.isVisible())               # one thing at a time
        self.assertTrue(m.isVisible())
        m.cancel()
        self.assertEqual(ran, [2])

    def test_modal_escape_b_and_close_cancel(self):
        w = self.win
        w.activateWindow()
        QApplication.processEvents()
        m, ran = w.modal, []
        for how in ('esc', 'b', 'close', 'cancel'):
            w._focus_search()
            w.confirm("Sure?", "Really.", "Yes", lambda: ran.append(how))
            if how == 'esc':
                self._key(QApplication.focusWidget(), Qt.Key.Key_Escape)
            elif how == 'b':
                w._escape()                                   # Esc's shortcut and a pad's B
            elif how == 'close':
                m.btn_close.click()
            else:
                m.btn_cancel.click()
            self.assertFalse(m.isVisible(), how)
            self.assertIs(QApplication.focusWidget(), w.search, how)
        self.assertEqual(ran, [])

    def test_modal_enter_follows_focus_and_can_submit(self):
        """Enter runs the focused button (Cancel, on a danger question) and,
        from the name field, saves when there is a name."""
        w = self.win
        w.activateWindow()
        QApplication.processEvents()
        m, ran, names = w.modal, [], []
        w.confirm("Sure?", "Really.", "Yes", lambda: ran.append(1))
        self._key(QApplication.focusWidget(), Qt.Key.Key_Return)      # on Cancel
        self.assertFalse(m.isVisible())
        self.assertEqual(ran, [])
        w.confirm("Sure?", "Really.", "Yes", lambda: ran.append(1), danger=False)
        self._key(QApplication.focusWidget(), Qt.Key.Key_Return)      # on the primary
        self.assertEqual(ran, [1])
        w.ask_collection_name("New collection", "", lambda n, look: names.append(n))
        self.assertIs(QApplication.focusWidget(), m.field)
        self.assertIs(w.default_focus(), m.field)
        self.assertFalse(m.primary.isEnabled())                       # no name yet
        self._key(m.field, Qt.Key.Key_Return)
        self.assertTrue(m.isVisible())
        m.field.setText("   ")
        self.assertFalse(m.primary.isEnabled())
        m.field.setText("  Couch  ")
        self.assertTrue(m.primary.isEnabled())
        self._key(m.field, Qt.Key.Key_Return)
        self.assertFalse(m.isVisible())
        self.assertEqual(names, ["Couch"])

    def test_modal_tab_and_arrows_stay_inside(self):
        w = self.win
        w.activateWindow()
        QApplication.processEvents()
        m = w.modal
        w._modal().prompt("Name in your library", "x", "Save", lambda n: None)
        chain = [m.field, m.btn_cancel, m.primary, m.btn_close]
        for want in chain[1:] + chain[:1]:
            self._key(QApplication.focusWidget(), Qt.Key.Key_Tab)
            self.assertIs(QApplication.focusWidget(), want)
        self._key(QApplication.focusWidget(), Qt.Key.Key_Backtab)
        self.assertIs(QApplication.focusWidget(), m.btn_close)
        m.primary.setFocus()
        for key in (Qt.Key.Key_Down, Qt.Key.Key_Right, Qt.Key.Key_Up, Qt.Key.Key_Up,
                    Qt.Key.Key_Left, Qt.Key.Key_Left, Qt.Key.Key_Down, Qt.Key.Key_Down):
            self._key(QApplication.focusWidget(), key)
            self.assertTrue(m.isAncestorOf(QApplication.focusWidget()), key)
        m.cancel()

    def test_modal_scrim_click_keeps_typed_text(self):
        from PyQt6.QtTest import QTest
        w = self.win
        w.activateWindow()
        QApplication.processEvents()
        m = w.modal
        w.ask_collection_name("New collection", "", lambda n, look: None)
        QTest.mouseClick(m, Qt.MouseButton.LeftButton, pos=QPoint(4, 4))
        self.assertFalse(m.isVisible())                       # nothing typed: it goes
        w.ask_collection_name("New collection", "", lambda n, look: None)
        QTest.keyClicks(m.field, "Co-op")
        QTest.mouseClick(m, Qt.MouseButton.LeftButton, pos=QPoint(4, 4))
        self.assertTrue(m.isVisible())                        # typed: a stray click keeps it
        QTest.mouseClick(m, Qt.MouseButton.LeftButton, pos=m.card.geometry().center())
        self.assertTrue(m.isVisible())
        self.assertEqual(m.field.text(), "Co-op")
        m.cancel()

    def test_theatre_confirm_uses_the_theatre_modal_at_scale(self):
        from nexus.gui.theatre import THEATRE_SCALE
        from nexus.gui.theme import SP
        w = self.win
        w.activateWindow()
        w.set_theatre(True)
        QApplication.processEvents()
        m = w.theatre_modal
        w.confirm("Quit it?", "Unsaved work is lost.", "Quit", lambda: None)
        self.assertTrue(m.isVisible())
        self.assertFalse(w.modal.isVisible())
        self.assertIs(m.parentWidget(), w.theatre)
        self.assertEqual(m.scale, THEATRE_SCALE)
        self.assertEqual(m.card.width(), max(min(int(440 * THEATRE_SCALE),
                                                 m.width() - 2 * int(SP['6'] * THEATRE_SCALE)),
                                             int(240 * THEATRE_SCALE)))
        self.assertLessEqual(m.card.height(), int(m.height() * 0.85))
        self.assertIs(w.nav_scope(), m)
        w._update_hints()
        self.assertEqual(w.hints._shown[1], (('a', 'Select'), ('b', 'Cancel')))
        w.toggle_quick()                                      # Guide: not over the question
        self.assertFalse(w.quick.isVisible())
        for act in ('start', 'page-next', 'view', 'search'):
            w._pad_action(act)                                # the pad answers it, nothing else
        self.assertTrue(w._theatre)
        self.assertTrue(m.isVisible())
        self.assertFalse(w.theatre.search.isVisible())
        w._escape()
        self.assertFalse(m.isVisible())
        w.set_theatre(False)

    def test_pad_types_a_name_with_the_keyboard_over_the_modal(self):
        """In Theatre the name modal opens first; A on its field brings the
        on-screen keyboard over it. B closes only the keyboard; Done puts the
        name in the field and moves to Save."""
        from nexus.gui.common import MAX_COLLECTION_NAME
        w = self.win
        w.activateWindow()
        w.set_theatre(True)
        QApplication.processEvents()
        m, kb, names = w.theatre_modal, w.theatre.search, []
        with mock.patch.object(w, '_steam_up', lambda: False):
            w.ask_collection_name("New collection", "", lambda n, look: names.append(n))
            self.assertTrue(m.isVisible())
            self.assertFalse(kb.isVisible())
            self.assertIs(QApplication.focusWidget(), m.field)
            w._update_hints()
            self.assertEqual(w.hints._shown[1][0], ('a', 'Type'))
            w._pad_action('keyboard')                         # A on the field
            self.assertTrue(kb.isVisible())
            self.assertIs(w.nav_scope(), kb)
            for ch in 'abc':
                kb.type(ch)
            w._escape()                                       # B: the keyboard only
            self.assertFalse(kb.isVisible())
            self.assertTrue(m.isVisible())
            self.assertEqual(m.field.text(), "")
            self.assertIs(QApplication.focusWidget(), m.field)
            w._pad_action('keyboard')
            for ch in 'couch':
                kb.type(ch)
            w._pad_action('search')                           # Y: a space
            kb.type('x')
            kb.keys['done'].click()
            self.assertFalse(kb.isVisible())
            self.assertTrue(m.isVisible())
            self.assertEqual(m.field.text(), "Couch x")
            self.assertIs(QApplication.focusWidget(), m.primary)
            m.primary.click()
            self.assertEqual(names, ["Couch x"])
            w.ask_collection_name("New collection", "", lambda n, look: names.append(n))
            w._pad_action('keyboard')
            for _ in range(MAX_COLLECTION_NAME + 5):
                kb.type('a')
            self.assertEqual(len(kb.query), MAX_COLLECTION_NAME)
            w._escape()
            w._escape()
            self.assertFalse(m.isVisible())
        w.set_theatre(False)

    def test_rename_in_library_is_a_modal(self):
        from nexus.gui.common import MAX_TITLE
        w = self.win
        g = w._games[0]
        self.addCleanup(w.prefs.overrides.pop, g['slug'], None)
        with mock.patch.object(w, 'reload_library'):
            w.on_game_action('rename-local', g)
            m = w.modal
            self.assertTrue(m.isVisible())
            self.assertEqual(m.title.text(), "Name in your library")
            self.assertEqual(m.field.text(), g['display_name'])
            self.assertEqual(m.field.maxLength(), MAX_TITLE)
            m.field.setText("My   own  name")
            m.primary.click()
        self.assertEqual(w.prefs.overrides[g['slug']], {'name': "My own name"})

    def test_modal_extra_button_cancels_then_runs(self):
        """open(extra=...): a danger button at the footer's left; it closes
        the modal (no primary) and then runs its function."""
        w = self.win
        m, ran = w.modal, []
        w.open_modal("Edit it", QLabel("body"), "Save", lambda: ran.append('save'),
                     extra=("Remove it", nx.G['trash'], lambda: ran.append(m.isVisible())))
        self.assertFalse(m.btn_extra.isHidden())
        self.assertEqual(m.btn_extra.text(), "Remove it")
        self.assertIn(m.btn_extra, m._focusables())
        m.btn_extra.click()
        self.assertEqual(ran, [False])                        # closed first, then run
        w.confirm("Sure?", "Really.", "Yes", lambda: None)
        self.assertTrue(m.btn_extra.isHidden())               # not carried to the next one
        self.assertNotIn(m.btn_extra, m._focusables())
        m.cancel()

    def test_modal_focus_argument_and_set_primary(self):
        """open(focus=...) starts on that body widget (default_focus answers
        with it) when it can take focus; extra_danger=False makes a plain
        footer button; set_primary relabels and re-asks can_submit."""
        from PyQt6.QtWidgets import QLineEdit, QVBoxLayout
        w = self.win
        w.activateWindow()
        QApplication.processEvents()
        m, ok = w.modal, [False]
        body = QWidget()
        lay = QVBoxLayout(body)
        ed, first, second = QLineEdit(), QPushButton("One"), QPushButton("Two")
        for x in (ed, first, second):
            lay.addWidget(x)
        w.open_modal("Pick", body, "Show", lambda: None, focus=second,
                     can_submit=lambda: ok[0],
                     extra=("Save it", nx.G['sparkles'], lambda: None), extra_danger=False)
        self.assertIs(QApplication.focusWidget(), second)          # not the text field
        self.assertIs(m.default_focus(), second)
        self.assertEqual(m.btn_extra.objectName(), "Ghost")
        self.assertFalse(m.primary.isEnabled())
        ok[0] = True
        m.set_primary("Show 3 games")
        self.assertEqual(m.primary.text(), "Show 3 games")
        self.assertTrue(m.primary.isEnabled())
        m.cancel()
        # A disabled (or missing) focus widget: the usual start, the field
        body = QWidget()
        lay = QVBoxLayout(body)
        ed, off = QLineEdit(), QPushButton("Off")
        off.setEnabled(False)
        lay.addWidget(ed)
        lay.addWidget(off)
        w.open_modal("Pick", body, "Show", lambda: None, focus=off,
                     extra=("Remove", nx.G['trash'], lambda: None))
        self.assertIs(QApplication.focusWidget(), ed)
        self.assertEqual(m.btn_extra.objectName(), "Danger")       # the default
        m.cancel()

    def test_collection_modal_name_and_look_apply_on_save(self):
        from nexus.gui.topbar import CollectionLookPicker
        w = self.win
        w.prefs.collections = {}
        w.prefs.collection_look = {}
        m = w.modal
        w.on_game_action('col-new', w._games[0])
        self.assertTrue(m.isVisible())
        self.assertEqual(m.title.text(), "New collection")
        picker = next(p for p in m.findChildren(CollectionLookPicker) if p.isVisible())
        self.assertIn(picker.swatches['love'], m._focusables())     # the pad walks it
        self.assertIn(picker.icons['sofa'], m._focusables())
        m.field.setText("Couch")
        picker.swatches['love'].click()
        picker.icons['sofa'].click()
        self.assertEqual(w.prefs.collections, {})                    # nothing until Save
        QTest.mouseClick(m, Qt.MouseButton.LeftButton, pos=QPoint(4, 4))
        self.assertTrue(m.isVisible())                               # a pick isn't thrown away
        m.primary.click()
        self.assertEqual(w.prefs.collections, {'Couch': ['alpha']})
        self.assertEqual(w.prefs.look_of('Couch'), {'color': 'love', 'icon': 'sofa'})
        # Rename from the Manage sheet: the same modal, on the current look.
        w._manage_collection('Couch')
        rename = next(b for b in w.sheet.findChildren(QPushButton)
                      if b.objectName() == 'SheetRow' and b.text() == "Rename…")
        rename.click()
        self.assertEqual(m.title.text(), "Rename collection")
        self.assertEqual(m.field.text(), "Couch")
        picker = next(p for p in m.findChildren(CollectionLookPicker) if p.isVisible())
        self.assertEqual((picker.color, picker.icon), ('love', 'sofa'))
        m.field.setText("Sofa")
        picker.swatches['gold'].click()
        m.primary.click()
        self.assertEqual(list(w.prefs.collections), ['Sofa'])
        self.assertEqual(w.prefs.look_of('Sofa'), {'color': 'gold', 'icon': 'sofa'})
        # A name that already exists keeps its own look.
        w.ask_collection_name("New collection", "", lambda n, look: w._create_collection(
            n, 'steam-1', look))
        m.field.setText("sofa")
        next(p for p in m.findChildren(CollectionLookPicker)
             if p.isVisible()).swatches['love'].click()
        m.primary.click()
        self.assertEqual(w.prefs.collections, {'Sofa': ['alpha', 'steam-1']})
        self.assertEqual(w.prefs.look_of('Sofa')['color'], 'gold')

    def test_collection_modal_cancel_applies_nothing(self):
        from nexus.gui.topbar import CollectionLookPicker
        w = self.win
        w.prefs.collections = {'Couch': []}
        w.prefs.collection_look = {'Couch': {'color': 'love'}}
        m = w.modal
        for how in ('esc', 'b', 'cancel'):
            w.ask_collection_name("Rename collection", "Couch",
                                  lambda n, look: w._rename_collection('Couch', n, look),
                                  w.prefs.look_of('Couch'))
            m.field.setText("Other")
            next(p for p in m.findChildren(CollectionLookPicker)
                 if p.isVisible()).swatches['gold'].click()
            if how == 'esc':
                self._key(QApplication.focusWidget(), Qt.Key.Key_Escape)
            elif how == 'b':
                w._escape()
            else:
                m.btn_cancel.click()
            self.assertFalse(m.isVisible(), how)
            self.assertEqual(w.prefs.collections, {'Couch': []}, how)
            self.assertEqual(w.prefs.collection_look, {'Couch': {'color': 'love'}}, how)

    def test_export_settings_is_a_modal(self):
        """Export…: a modal with the art and secrets switches (both off each
        time), then the system's save dialog, then the CLI."""
        from nexus.gui.settings import Switch
        w = self.win
        w.go(w.SETTINGS)
        QApplication.processEvents()
        page, m = w.settings, w.modal
        self.assertFalse(hasattr(page, 'bk_art'))                  # no longer Settings rows
        sent = []
        page.request.connect(lambda args, *rest: sent.append(args))
        for pick, want in (((), []), ((0, 1), ['--with-art', '--with-secrets'])):
            page._export()
            self.assertTrue(m.isVisible())
            self.assertEqual(m.title.text(), "Export your settings")
            self.assertEqual(m.primary.text(), "Export")
            sws = [x for x in m.findChildren(Switch) if x.isVisible()]
            self.assertEqual([x.accessibleName() for x in sws],
                             ["Include artwork images", "Include keys and passwords"])
            self.assertFalse(any(x.isChecked() for x in sws))       # off each open
            for i in pick:
                sws[i].click()
            with mock.patch('nexus.gui.settings_system.QFileDialog.getSaveFileName',
                            return_value=('/tmp/x.tar.gz', '')) as dlg:
                m.primary.click()
            self.assertEqual(dlg.call_count, 1)
            self.assertFalse(m.isVisible())
            self.assertEqual(sent[-1], ['--export-settings', '/tmp/x.tar.gz', *want])
        # Cancel: no save dialog, nothing sent; the dialog's Cancel: nothing sent.
        page._export()
        with mock.patch('nexus.gui.settings_system.QFileDialog.getSaveFileName') as dlg:
            w._escape()
            self.assertEqual(dlg.call_count, 0)
            page._export()
            dlg.return_value = ('', '')
            m.primary.click()
        self.assertEqual(len(sent), 2)

    def test_switching_theatre_cancels_a_modal(self):
        w = self.win
        ran = []
        w.confirm("Sure?", "Really.", "Yes", lambda: ran.append(1))
        w.set_theatre(True)
        self.assertFalse(w.modal.isVisible())
        w.confirm("Sure?", "Really.", "Yes", lambda: ran.append(2))
        self.assertTrue(w.theatre_modal.isVisible())
        w.set_theatre(False)
        self.assertFalse(w.theatre_modal.isVisible())
        self.assertEqual(ran, [])

    def test_theatre_never_opens_a_desktop_menu(self):
        """X, right-click and the hero's ⋮ all lead to the controller sheet in
        Theatre — and right-click no longer opens the game page underneath."""
        from PyQt6.QtCore import QPoint
        from PyQt6.QtGui import QContextMenuEvent
        w = self.win
        w.set_theatre(True)
        QApplication.processEvents()
        self.assertTrue(w.theatre.hero.btn_more.isHidden())
        self.assertEqual(w.theatre.hero.btn_more.focusPolicy(), Qt.FocusPolicy.NoFocus)
        # A Home tile (X on a Library row's tile is See all, w-100).
        tile = next(t for t in w.theatre.home.findChildren(nx.GameTile) if not t.isHidden())
        tile.setFocus()
        self._key(tile, Qt.Key.Key_Menu)                    # X
        self.assertTrue(w.theatre_sheet.isVisible())
        self.assertIsNone(QApplication.activePopupWidget())
        self.assertIs(w.nav_scope(), w.theatre_sheet)
        self.assertTrue(w.theatre_sheet.isAncestorOf(QApplication.focusWidget()))
        keys = [b.text() for b in w.theatre_sheet.findChildren(QPushButton)]
        self.assertFalse(any('folder' in k or 'winecfg' in k for k in keys), keys)
        w._escape()                                            # B closes just the sheet
        self.assertFalse(w.theatre_sheet.isVisible())
        self.assertTrue(w._theatre)
        QApplication.sendEvent(tile, QContextMenuEvent(QContextMenuEvent.Reason.Mouse,
                                                       QPoint(5, 5), tile.mapToGlobal(QPoint(5, 5))))
        QApplication.processEvents()
        self.assertTrue(w.theatre_sheet.isVisible())
        self.assertFalse(w.theatre.details.isVisible())
        w._escape()
        w.theatre.open_game(w._games[0])
        QApplication.processEvents()
        w.theatre.details.btn_opts.click()
        self.assertTrue(w.theatre_sheet.isVisible())
        w._escape()
        self.assertTrue(w.theatre.details.isVisible())         # still on the game page
        w.set_theatre(False)

    def _quick_scope(self, w):
        """The menu is open, the D-pad stays in it, focus on Exit Theatre."""
        QApplication.processEvents()
        self.assertTrue(w.quick.isVisible())
        self.assertEqual(w.quick.state, 'list')
        self.assertIs(w.nav_scope(), w.quick)
        self.assertIs(QApplication.focusWidget(), w.quick.buttons['exit-theatre'])

    def test_quick_menu_from_every_theatre_screen(self):
        """Guide / Start / F10 open the quick menu over Home, Library, the
        game page (stage and drawer), search and an Options sheet; B closes
        it and leaves that screen as it was, still in Theatre."""
        w = self.win
        w.activateWindow()
        w.set_theatre(True)
        QApplication.processEvents()
        th = w.theatre
        th.hero.btn.setFocus()
        w._pad_action('quick')                                  # Guide, on Home
        self._quick_scope(w)
        self.assertEqual([b.text() for b in w.quick.default_focus().parent().findChildren(
            QPushButton)], ["Settings", "Exit Theatre", "Quit Nexus"])
        self.assertFalse(w.quick.pads.isVisibleTo(w.quick))     # no pad, no strip
        w._escape()                                             # B closes it
        self.assertFalse(w.quick.isVisible())
        self.assertIs(QApplication.focusWidget(), th.hero.btn)  # back where it was
        w._pad_action('page-next')                              # Library
        QApplication.processEvents()                            # its first tile takes focus
        self.assertEqual(th.tabs.current(), 'library')
        w._pad_action('start')                                  # Start
        self._quick_scope(w)
        w._pad_action('page-prev')                              # LB waits under the menu
        self.assertEqual(th.tabs.current(), 'library')
        w._pad_action('search')                                 # so does Y
        self.assertFalse(th.search.isVisible())
        w._pad_action('start')                                  # Start again closes it
        self.assertFalse(w.quick.isVisible())
        th.open_game(w._games[1])                               # the stage
        QApplication.processEvents()
        w.toggle_quick()                                        # F10
        self._quick_scope(w)
        w._escape()
        self.assertTrue(th.details.isVisible())
        th.details.cycle_section(1)                             # the drawer
        self.assertTrue(th.details.expanded())
        w._pad_action('quick')
        self._quick_scope(w)
        w._escape()
        self.assertTrue(th.details.expanded())                  # the drawer stays open
        th.details.btn_opts.click()                             # X Options
        self.assertTrue(w.theatre_sheet.isVisible())
        w._pad_action('quick')                                  # the menu replaces it
        self.assertFalse(w.theatre_sheet.isVisible())
        self._quick_scope(w)
        w._escape()
        th.close_game()
        th.open_search()                                        # search
        QApplication.processEvents()
        w._pad_action('quick')
        self._quick_scope(w)
        w._escape()
        self.assertTrue(th.search.isVisible())
        self.assertTrue(w._theatre)
        # F10 and the remote's Home key are shortcuts of the window.
        keys = {s.key().toString(): s for s in w.findChildren(QShortcut)}
        keys['F10'].activated.emit()
        self.assertTrue(w.quick.isVisible())
        keys['Home Page'].activated.emit()
        self.assertFalse(w.quick.isVisible())
        w.set_theatre(False)

    def test_quick_menu_b_order_and_confirms(self):
        """B: the question, then the list (focus back on its row), then the
        menu, then Theatre's own order; never out of Theatre. Quit Nexus
        asks only with jobs running, Cancel focused."""
        w = self.win
        w.activateWindow()
        w.set_theatre(True)
        th = w.theatre
        th.open_game(w._games[0])
        QApplication.processEvents()
        w.toggle_quick()
        q = w.quick
        quit_row = q.buttons['quit']
        quit_row.setFocus()
        with mock.patch.object(w, '_quit_reasons', return_value=["1 job(s) are running."]), \
                mock.patch.object(w, 'quit_after_jobs') as quit_jobs, \
                mock.patch.object(w, 'close') as close:
            quit_row.click()
            self.assertEqual(q.state, 'confirm')
            self.assertEqual(QApplication.focusWidget().text(), "Cancel")
            self.assertTrue(any("1 job(s)" in lab.text() for lab in q.findChildren(QLabel)))
            w._escape()                                         # B: back to the list
            self.assertEqual(q.state, 'list')
            self.assertIs(QApplication.focusWidget(), q.buttons['quit'])
            q.buttons['quit'].click()
            next(b for b in q.findChildren(QPushButton) if b.text() == "Cancel").click()
            self.assertEqual(q.state, 'list')                   # Cancel: the same
            q.buttons['quit'].click()
            next(b for b in q.findChildren(QPushButton)
                 if b.text() == "Quit anyway" and b.isVisible()).click()
            quit_jobs.assert_called_once_with()
            self.assertFalse(q.isVisible())
            close.assert_not_called()
        with mock.patch.object(w, '_quit_reasons', return_value=[]), \
                mock.patch.object(w, 'close') as close:
            w.toggle_quick()
            q.buttons['quit'].click()                           # nothing running: no question
            close.assert_called_once_with()
            self.assertTrue(w._tray_quit)
            w._tray_quit = False
        self.assertFalse(q.isVisible())
        w.toggle_quick()
        w._escape()                                             # B: the list closes
        self.assertFalse(q.isVisible())
        self.assertTrue(th.details.isVisible())
        w._escape()                                             # then Theatre's order
        self.assertFalse(th.details.isVisible())
        for _ in range(3):
            w._escape()
        self.assertTrue(w._theatre)                             # B never leaves
        w.toggle_quick()
        w.set_theatre(False)                                    # leaving closes it
        self.assertFalse(q.isVisible())
        w.set_theatre(True)
        w.toggle_quick()
        q.buttons['exit-theatre'].click()                       # Exit Theatre: no question
        self.assertFalse(w._theatre)
        self.assertFalse(q.isVisible())
        self.assertIs(w.shell.currentWidget(), w.desk)

    def test_quick_menu_holds_off_the_screensaver(self):
        w = self.win
        w.set_theatre(True)
        with mock.patch.object(w, 'isActiveWindow', return_value=True), \
                mock.patch.object(w.attract, 'start') as start:
            w._maybe_attract()
            self.assertEqual(start.call_count, 1)               # nothing open: it starts
            w.toggle_quick()
            w._maybe_attract()
            self.assertEqual(start.call_count, 1)               # menu open: it waits
        w.set_theatre(False)

    def test_quick_menu_pad_strip(self):
        w = self.win
        w.set_theatre(True)
        w.quick.open(w._quick_rows(), [{'name': 'Wireless Controller', 'percent': 64,
                                        'charging': False}])
        self.assertTrue(w.quick.pads.isVisibleTo(w.quick))
        texts = [lab.text() for lab in w.quick.pads.findChildren(QLabel)]
        self.assertIn('Wireless Controller', texts)
        self.assertIn('64%', texts)
        w.quick.open(w._quick_rows(), [{'name': 'Pad', 'percent': None, 'charging': False}])
        self.assertNotIn('64%', [lab.text() for lab in w.quick.pads.findChildren(QLabel)
                                 if not lab.isHidden()])
        w.set_theatre(False)

    # ---- Now playing (w-59) ----
    def _play(self, w, g, minutes=42):
        """`g` is running, as the poll would see it, started `minutes` ago."""
        w._apply_running({g['slug']})
        w._session_start[g['slug']] -= timedelta(minutes=minutes)
        w._mark_states()
        QApplication.processEvents()

    def test_quick_menu_now_playing(self):
        """While a game runs the menu shows it (art, minutes, name) with
        Resume focused and Quit game; Quit game asks first, Cancel focused,
        naming the game; starting: Resume only; nothing running: no card,
        Exit Theatre focused."""
        w = self.win
        w.activateWindow()
        w.set_theatre(True)
        g = w._games[1]
        runs = []
        with mock.patch.object(w, 'run', lambda *a, **k: runs.append(a)), \
                mock.patch.object(w, 'resume_game') as resume:
            self._play(w, g)
            w.toggle_quick()
            q = w.quick
            QApplication.processEvents()
            self.assertTrue(q.now.isVisibleTo(q))
            self.assertIn("NOW PLAYING", q.now_sub.text())
            self.assertIn("42 MIN", q.now_sub.text())
            self.assertEqual(q.now_title.text(), g['display_name'])
            self.assertIs(QApplication.focusWidget(), q.buttons['resume'])
            self.assertEqual(list(q.buttons), ['resume', 'quit-game', 'settings', 'exit-theatre',
                                               'quit'])
            self.assertTrue(q.buttons['quit-game'].property('danger'))
            q.buttons['quit-game'].setFocus()
            q.buttons['quit-game'].click()                  # asks, in the panel
            self.assertEqual(q.state, 'confirm')
            self.assertFalse(q.now.isVisibleTo(q))
            self.assertEqual(QApplication.focusWidget().text(), "Cancel")
            self.assertTrue(any(lab.text() == f"Quit {g['display_name']}?"
                                for lab in q.findChildren(QLabel)))
            self.assertEqual(runs, [])
            w._escape()                                     # B: back, on Quit game
            self.assertEqual(q.state, 'list')
            self.assertIs(QApplication.focusWidget(), q.buttons['quit-game'])
            q.buttons['quit-game'].click()
            next(b for b in q.findChildren(QPushButton)
                 if b.text() == "Quit game" and b.isVisible()).click()
            self.assertFalse(q.isVisible())
            self.assertEqual(runs[-1][0], ['--stop', g['slug']])
            self.assertEqual(runs[-1][3], 'tool')           # a quick job, off the GUI thread
            w.toggle_quick()
            q.buttons['resume'].click()                     # Resume: the menu goes
            resume.assert_called_once()
            self.assertEqual(resume.call_args[0][0]['slug'], g['slug'])
            self.assertFalse(q.isVisible())
            w._apply_running(set())                         # it closed
            w._launching[g['slug']] = time.monotonic()       # another start
            w._mark_states()
            w.toggle_quick()
            self.assertIn("STARTING", q.now_sub.text())
            self.assertEqual(list(q.buttons), ['resume', 'settings', 'exit-theatre', 'quit'])
            self.assertIs(QApplication.focusWidget(), q.buttons['resume'])
            w.toggle_quick()
            w._launching.clear()
            w._mark_states()
            w.toggle_quick()                                # nothing running
            self.assertFalse(q.now.isVisibleTo(q))
            self.assertIs(QApplication.focusWidget(), q.buttons['exit-theatre'])
            w.toggle_quick()
        w.set_theatre(False)

    def _sync_threads(self):
        """win_controller's background work, done at once."""
        def sync(fn, cb):
            cb(fn(), None)
        p = mock.patch('nexus.gui.win_controller.in_thread', sync)
        p.start()
        self.addCleanup(p.stop)

    def test_quick_menu_never_waits_on_the_system(self):
        """w-301: power_caps() and power() run off the GUI thread. A system
        that doesn't answer costs the POWER rows, not the menu; its answer
        leaves an open menu alone and is there at the next opening."""
        w = self.win
        w.activateWindow()
        main, seen, go = threading.get_ident(), [], threading.Event()
        self.addCleanup(go.set)

        def caps():
            seen.append(threading.get_ident())
            go.wait(20)
            return {'sleep'}

        def power(action):
            seen.append(threading.get_ident())
            return False
        self.power_caps.side_effect, self.power.side_effect = caps, power
        w.set_theatre(True)
        q = w.quick
        plain = ['settings', 'exit-theatre', 'quit']
        w.toggle_quick()                                    # still no answer
        self.assertEqual(list(q.buttons), plain)
        w.toggle_quick()
        w.toggle_quick()
        self.assertLessEqual(len(seen), 1)                  # one question at a time
        focus = QApplication.focusWidget()
        go.set()
        self._until(lambda: w._power_caps)
        self.assertEqual(list(q.buttons), plain)            # open: nothing jumps
        self.assertIs(QApplication.focusWidget(), focus)
        w.toggle_quick()
        w.toggle_quick()
        self.assertEqual(list(q.buttons), plain + ['power-sleep'])
        with mock.patch.object(w, 'toast') as toast:
            q.buttons['power-sleep'].click()
            self._until(lambda: toast.called)
        self.assertIn("sleep", toast.call_args.args[0])
        self._until(lambda: not w._power_reading)
        self.assertNotIn(main, seen)
        w.set_theatre(False)

    def _until(self, ready, seconds=10):
        end = time.monotonic() + seconds
        while not ready() and time.monotonic() < end:
            QApplication.processEvents()
            time.sleep(0.005)
        self.assertTrue(ready())

    def test_quick_menu_power_rows(self):
        """POWER rows follow power_caps() at the bottom; Sleep acts at once,
        Restart and Shut down ask in the panel (Cancel focused, B backs out),
        prefs are saved before power() runs, and a refusal only toasts."""
        w = self.win
        self._sync_threads()
        w.activateWindow()
        w.set_theatre(True)
        q = w.quick
        w.toggle_quick()
        self.assertEqual(list(q.buttons), ['settings', 'exit-theatre', 'quit'])   # no section
        w.toggle_quick()
        self.power_caps.return_value = {'sleep', 'restart', 'shutdown'}
        order = []
        self.power.side_effect = lambda a: order.append(('power', a)) or True
        with mock.patch.object(w.prefs, 'save', lambda: order.append(('save',))):
            w.toggle_quick()
            self.assertEqual(list(q.buttons), ['settings', 'exit-theatre', 'quit', 'power-sleep',
                                               'power-restart', 'power-shutdown'])
            self.assertIs(QApplication.focusWidget(), q.buttons['exit-theatre'])
            q.buttons['power-restart'].setFocus()
            q.buttons['power-restart'].click()
            self.assertEqual(q.state, 'confirm')
            self.assertEqual(QApplication.focusWidget().text(), "Cancel")
            self.power.assert_not_called()
            w._escape()                                         # B: back on the row
            self.assertEqual(q.state, 'list')
            self.assertIs(QApplication.focusWidget(), q.buttons['power-restart'])
            q.buttons['power-shutdown'].click()
            next(b for b in q.findChildren(QPushButton)
                 if b.text() == "Shut down" and b.isVisible()).click()
            self.assertEqual(order, [('save',), ('power', 'shutdown')])
            self.assertFalse(q.isVisible())
            order.clear()
            w.toggle_quick()
            q.buttons['power-sleep'].click()                    # no question
            self.assertEqual(order, [('save',), ('power', 'sleep')])
            self.power.side_effect = None
            self.power.return_value = False
            with mock.patch.object(w, 'toast') as toast:
                w.toggle_quick()
                q.buttons['power-sleep'].click()
                toast.assert_called_once()
        w.set_theatre(False)

    BT_DUALSENSE = '050057564c050000e60c000000810000'       # SDL GUID: Bluetooth, 054c:0ce6

    def test_quick_menu_turn_off_controller(self):
        """w-74: POWER's Turn off controller shows for the one Bluetooth pad
        the platform can disconnect, first in the section; it disconnects
        that pad's address, its removal is quiet and keeps Theatre, and its
        next power-on doesn't bring Theatre back after leaving by hand."""
        self._sync_threads()
        w, toasts = self._auto_setup()
        q = w.quick
        g = w.ctrl.pads
        self._pads('DualSense')
        g.guids = {0: self.BT_DUALSENSE}
        self.bluetooth_pads.return_value = ['a0:ab:51:12:34:56']
        self.power_caps.return_value = {'sleep'}
        w.set_theatre(True)
        w.toggle_quick()
        self.assertEqual(list(q.buttons), ['settings', 'exit-theatre', 'quit', 'pad-off',
                                           'power-sleep'])
        self.assertEqual(q.buttons['pad-off'].text().strip(), "Turn off controller")
        self.bluetooth_pads.assert_called_with([(0x054c, 0x0ce6)])
        q.buttons['pad-off'].click()
        self.bluetooth_disconnect.assert_called_once_with('a0:ab:51:12:34:56')
        self.assertFalse(q.isVisible())
        self._pads()
        toasts.clear()
        w._pad_disconnected('DualSense')                    # BlueZ let it go
        self.assertEqual(toasts, [])
        self.assertTrue(w._theatre)
        self.assertFalse(w._pad_leave_timer.isActive())
        w.set_theatre(False)                                # by the keyboard, later
        self._pads('DualSense')
        w._pad_connected('DualSense', 'ps', self.BT_DUALSENSE, True)   # the PS button again
        self.assertFalse(w._theatre)
        self.assertEqual(len(toasts), 1)                    # the usual "connected"
        self.assertIn("DualSense connected", toasts[0])
        self._pads()                                        # only that one power-on
        w._pad_disconnected('DualSense')
        self.assertEqual(len(toasts), 2)                    # an ordinary disconnect toasts
        self._pads('DualSense')
        w._pad_connected('DualSense', 'ps', self.BT_DUALSENSE, True)
        self.assertTrue(w._theatre and w._theatre_auto)
        w.set_theatre(False)

    def test_turn_off_controller_hidden(self):
        """No row without a single Bluetooth pad the platform can
        disconnect: Windows or no bluetoothctl (empty answer), a wired pad,
        two pads, a pad SDL gave no GUID for. A failed start toasts."""
        w, toasts = self._auto_setup()
        q = w.quick
        g = w.ctrl.pads
        w.set_theatre(True)

        def rows():
            w.toggle_quick()
            keys = list(q.buttons)
            w.toggle_quick()
            return keys
        self._pads('DualSense')
        g.guids = {0: self.BT_DUALSENSE}
        self.assertNotIn('pad-off', rows())                 # the platform found no address
        self.bluetooth_pads.return_value = ['a0:ab:51:12:34:56']
        self.assertIn('pad-off', rows())
        self.bluetooth_pads.reset_mock()
        g.guids = {0: '030000004c050000e60c000000810000'}   # on USB
        self.assertNotIn('pad-off', rows())
        self.bluetooth_pads.assert_not_called()
        g.guids = {0: ''}
        self.assertNotIn('pad-off', rows())
        self._pads('DualSense', 'DualSense')
        g.guids = {0: self.BT_DUALSENSE, 1: self.BT_DUALSENSE}
        self.assertNotIn('pad-off', rows())                 # which one?
        self._pads('DualSense', 'Steam Virtual Gamepad', virtual={1})
        self.assertIn('pad-off', rows())                    # Steam's copy isn't a second pad
        self.bluetooth_disconnect.return_value = False
        w.toggle_quick()
        q.buttons['pad-off'].click()
        self.assertEqual(toasts, ["Couldn't turn the controller off."])
        self.assertEqual(w._pad_off, {})
        w.set_theatre(False)

    def test_guide_hold_power_off_is_quiet(self):
        """w-74: a pad turned off by holding Guide goes without a toast, an
        auto Theatre stays (no leave timer), and switching it on again doesn't
        enter Theatre. Marked over PAD_OFF_S ago, it's an ordinary disconnect."""
        from nexus.gui import win_controller
        w, toasts = self._auto_setup()
        self._pads('DualSense')
        w._pad_connected('DualSense', 'ps', 'g', True)
        self.assertTrue(w._theatre_auto)
        toasts.clear()
        w._pad_turned_off('DualSense')
        self._pads()
        w._pad_disconnected('DualSense')
        self.assertEqual(toasts, [])
        self.assertFalse(w._pad_leave_timer.isActive())
        self.assertTrue(w._theatre)
        self.assertFalse(w._theatre_auto)                   # Theatre is the user's now
        w.set_theatre(False)
        self._pads('DualSense')
        w._pad_connected('DualSense', 'ps', 'g', True)
        self.assertFalse(w._theatre)
        # On the desktop, a mark that never saw its removal goes stale.
        w._pad_turned_off('DualSense')
        self._pads()
        later = win_controller.time.monotonic() + win_controller.PAD_OFF_S + 1
        with mock.patch.object(win_controller.time, 'monotonic', return_value=later):
            w._pad_disconnected('DualSense')
        self.assertEqual(toasts[-1], "DualSense disconnected.")
        self._pads('DualSense')
        w._pad_connected('DualSense', 'ps', 'g', True)
        self.assertTrue(w._theatre)
        w.set_theatre(False)

    def _close_game(self, w, g, minutes):
        """`g` ran for `minutes` and has just closed (history not written)."""
        self._play(w, g, minutes)
        with mock.patch('nexus.history.record'):
            w._apply_running(set())

    def _press(self, key, w=None):
        from PyQt6.QtCore import QEvent
        from PyQt6.QtGui import QKeyEvent
        QApplication.sendEvent(w or QApplication.focusWidget(),
                               QKeyEvent(QEvent.Type.KeyPress, key, Qt.KeyboardModifier.NoModifier))
        QApplication.processEvents()

    def test_theatre_settings_rows_save_and_stop_at_ends(self):
        """w-63: the gear opens Theatre's settings on the last row used;
        Left/Right step and stop at the ends, A steps and wraps, Up/Down
        move rows; each change lands in prefs.controls (the appearance goes
        through the queue); volume is greyed while sounds are off; B closes
        and gives focus back to the gear."""
        w = self.win
        w.activateWindow()
        w.set_theatre(True)
        QApplication.processEvents()
        st = w.theatre_settings
        rows = st.rows_by_key
        w.theatre.btn_settings.setFocus()
        w.theatre.btn_settings.click()                          # the gear
        QApplication.processEvents()
        self.assertTrue(st.isVisible())
        self.assertIs(w._open_sheet(), st)
        self.assertIs(w.nav_scope(), st)
        self.assertIs(QApplication.focusWidget(), rows['pad_a'])
        from nexus.gui.theatre_settings import HELP
        self.assertEqual(st.help.text(), HELP['pad_a'])         # the focused row's help
        self.assertEqual(w.hints._shown[1][:3], (('a', 'Change'), ('← →', 'Adjust'),
                                                 ('b', 'Done')))
        self._press(Qt.Key.Key_Left)                              # already the first choice
        self.assertEqual(w.prefs.controls['pad_a'], 'details')
        self._press(Qt.Key.Key_Right)
        self.assertEqual(w.prefs.controls['pad_a'], 'play')
        self.assertTrue(w.theatre.a_plays)                      # applied at once
        self._press(Qt.Key.Key_Right)                             # the end: stays
        self.assertEqual(w.prefs.controls['pad_a'], 'play')
        rows['pad_a'].click()                                   # A wraps round
        self.assertEqual(w.prefs.controls['pad_a'], 'details')
        self._press(Qt.Key.Key_Down)                              # Down: the next row
        self.assertIs(QApplication.focusWidget(), rows['theatre_on_pad'])
        rows['theatre_on_pad'].click()
        self.assertIs(w.prefs.controls['theatre_on_pad'], True)
        rows['theatre_start'].setFocus()
        for _ in range(4):
            self._press(Qt.Key.Key_Right)
        self.assertEqual(w.prefs.controls['theatre_start'], 'always')
        # Volume: greyed while sounds are off, then 10 steps that stop at 100.
        self.assertFalse(w.prefs.controls['sounds'])
        self.assertFalse(rows['volume'].isEnabled())
        rows['sounds'].setFocus()
        self._press(Qt.Key.Key_Right)
        self.assertTrue(w.prefs.controls['sounds'])
        self.assertTrue(rows['volume'].isEnabled())
        rows['volume'].setFocus()
        for _ in range(7):
            self._press(Qt.Key.Key_Right)
        self.assertEqual(w.prefs.controls['volume'], 100)
        self.assertEqual(rows['volume'].meter.value, 100)
        self.assertEqual(rows['volume'].text.text(), "100%")
        # The look goes through the appearance queue (one restyle), not controls.
        with mock.patch.object(w, '_queue_appearance') as q:
            rows['theme'].setFocus()
            self._press(Qt.Key.Key_Right)
            ap = q.call_args[0][0]
            self.assertEqual(ap['theme'], list(nx.THEMES)[1])
            self.assertEqual(ap['accent'], w.prefs.appearance['accent'])
            rows['art_tint'].setFocus()
            rows['art_tint'].click()
            self.assertFalse(q.call_args[0][0]['art_tint'])
            self.assertEqual(q.call_args[0][0]['theme'], w.prefs.appearance['theme'])
        self.assertNotIn('theme', w.prefs.controls)
        w._escape()                                             # B: closed, focus on the gear
        self.assertFalse(st.isVisible())
        self.assertIs(QApplication.focusWidget(), w.theatre.btn_settings)
        w.theatre.btn_settings.click()                          # the last row used, again
        QApplication.processEvents()
        self.assertIs(QApplication.focusWidget(), rows['art_tint'])
        self.assertEqual(rows['theme'].value, w.prefs.appearance['theme'])   # synced on open
        # X closes too; the foot leaves Theatre for desktop Settings.
        self._press(Qt.Key.Key_Menu)
        self.assertFalse(st.isVisible())
        w.open_theatre_settings()
        st.btn_all.click()
        self.assertFalse(w._theatre)
        self.assertEqual(w.current(), w.SETTINGS)
        self.assertEqual(w.settings.current_category(), 'playing')

    def test_theatre_accounts_rows_from_the_cli_without_settings(self):
        """w-237: Theatre's sheet has an ACCOUNTS group, a row per account with
        its chip's word; the stores' rows from the CLI's status, the rest from
        config.toml and the last friends answer. Desktop Settings stays unbuilt."""
        w = self.win
        calls = []
        with patch_gui('cli_json', lambda args, cb, *a, **k: calls.append((list(args), cb))):
            built = w.page_built(w.SETTINGS)
            w.activateWindow()
            w.set_theatre(True)
            QApplication.processEvents()
            w.open_theatre_settings()
            rows = w.theatre_settings.rows_by_key
            self.assertEqual([k for k in rows if k.startswith('account.')],
                             ['account.gog', 'account.epic', 'account.gamedb', 'account.sgdb',
                              'account.steam'])
            self.assertEqual(rows['account.epic'].text.text(), "Looking\u2026")
            epic = next(cb for args, cb in calls if args[:2] == ['--store-status', 'epic'])
            epic({'signed_in': True, 'count': 4, 'synced_at': None,
                  'error': {'kind': 'auth', 'message': "again", 'at': 1700000000.0}}, '')
            self.assertEqual(rows['account.epic'].text.text(), "Needs you")
            rows['account.epic'].setFocus()
            QApplication.processEvents()
            self.assertIn("4 games stay listed", w.theatre_settings.help.text())
            self.assertEqual(rows['account.sgdb'].text.text(),
                             "Linked" if w.config.get('api_key') else "Not linked")
            w.theatre_settings.sync(w.prefs.controls, w.prefs.appearance)   # values skip them
            self.assertEqual(rows['account.epic'].text.text(), "Needs you")
            self.assertEqual(w.page_built(w.SETTINGS), built)
            w.theatre_settings.close_sheet()
            w.set_theatre(False)

    def test_theatre_account_rows_act(self):
        """w-237: A on a linked store syncs it; on an account to set up it
        leaves Theatre for that account's page in Settings."""
        w = self.win
        calls = []
        with patch_gui('cli_json', lambda args, cb, *a, **k: calls.append((list(args), cb))), \
                mock.patch.object(w, '_on_request') as req:
            w.set_theatre(True)
            w.open_theatre_settings()
            rows = w.theatre_settings.rows_by_key
            gog = next(cb for args, cb in calls if args[:2] == ['--store-status', 'gog'])
            gog({'signed_in': True, 'count': 2, 'synced_at': None, 'error': None}, '')
            rows['account.gog'].click()
            self.assertEqual(req.call_args[0][0], ['--store-sync', 'gog'])
            self.assertTrue(w._theatre)
            calls.clear()                                    # the sync ends: chips ask again
            job = nx.Job([*nx.CLI, '--store-sync', 'gog'], "Reading games", None, 'task')
            job.state = 'done'
            w._job_done(job)
            self.assertIn(['--store-status', 'gog', '--json'], [a for a, _ in calls])
            w.config = {**w.config, 'api_key': None}
            w._push_theatre_accounts()
            rows['account.sgdb'].click()                     # Add a key: the desktop
        self.assertFalse(w._theatre)
        self.assertEqual(w.current(), w.SETTINGS)
        self.assertEqual(w.settings.current_category(), 'accounts')
        self.assertEqual(w.settings.categories['accounts'].view, 'sgdb')

    def test_theatre_settings_sync_desktop(self):
        """w-63: a change on the couch shows in desktop Settings, and one made
        on the desktop shows in the sheet next time it opens."""
        w = self.win
        s = w.settings                                          # built
        self.assertEqual(s.categories['playing'].title, "Playing")
        self.assertEqual(s.row_of[s.ctl_on_pad].key, 'playing.theatre_on_pad')
        w.set_theatre(True)
        w.open_theatre_settings()
        rows = w.theatre_settings.rows_by_key
        rows['week_home'].click()
        rows['sounds'].click()
        rows['volume'].step(1)
        rows['theatre_start'].step(1)
        rows['attract'].step(1)
        self.assertFalse(s.ctl_week.isChecked())
        self.assertTrue(s.ctl_sounds.isChecked())
        self.assertTrue(s.ctl_volume.isEnabled())
        self.assertEqual(s.ctl_volume.currentData(), 60)
        self.assertEqual(s.ctl_start.currentData(), 'tv')
        self.assertEqual(s.ctl_attract.currentData(), w.prefs.controls['attract'])
        with mock.patch.object(w, '_queue_appearance'):
            rows['art_tint'].click()
        self.assertFalse(s.appearance.ap['art_tint'])
        w.theatre_settings.close_sheet()
        w.set_theatre(False)
        # The desktop's switches and combos reach prefs (both wiring lists).
        s.ctl_on_pad.setChecked(True)
        s.ctl_week.setChecked(True)
        s.ctl_sounds.setChecked(False)
        self.assertFalse(s.ctl_volume.isEnabled())               # greyed while sounds are off
        s.ctl_start.setCurrentIndex(s.ctl_start.findData('always'))
        s.ctl_start.activated.emit(s.ctl_start.currentIndex())
        s.ctl_volume.setCurrentIndex(s.ctl_volume.findData(20))
        s.ctl_volume.activated.emit(s.ctl_volume.currentIndex())
        c = w.prefs.controls
        self.assertEqual((c['theatre_on_pad'], c['week_home'], c['sounds'], c['theatre_start'],
                          c['volume']), (True, True, False, 'always', 20))
        w.set_theatre(True)
        w.open_theatre_settings()
        self.assertTrue(rows['theatre_on_pad'].switch.isChecked())
        self.assertEqual(rows['theatre_start'].value, 'always')
        self.assertEqual(rows['volume'].value, 20)
        self.assertFalse(rows['volume'].isEnabled())
        w.set_theatre(False)
        self.assertFalse(w.theatre_settings.isVisible())

    def test_quick_menu_settings_row(self):
        """w-63: the quick menu's Settings closes the menu and opens the
        sheet; B on it goes back to where the menu was opened from."""
        w = self.win
        w.activateWindow()
        w.set_theatre(True)
        QApplication.processEvents()
        w.theatre.hero.btn.setFocus()
        w.toggle_quick()
        self.assertIn('settings', w.quick.buttons)
        w.quick.buttons['settings'].click()
        QApplication.processEvents()
        self.assertFalse(w.quick.isVisible())
        self.assertTrue(w.theatre_settings.isVisible())
        self.assertIsInstance(QApplication.focusWidget(), nx.CouchRow)
        w._maybe_attract()                                      # the screensaver waits
        self.assertFalse(w.attract.running)
        w._pad_action('page-next')                              # no tab switch underneath
        self.assertEqual(w.theatre.tabs.current(), 'home')
        w.toggle_quick()                                        # Guide: the menu replaces it
        self.assertFalse(w.theatre_settings.isVisible())
        self.assertTrue(w.quick.isVisible())
        w._escape()
        self.assertIs(QApplication.focusWidget(), w.theatre.hero.btn)
        w.set_theatre(False)

    def test_theatre_week_card(self):
        """w-63: Your week sits after Jump back in, hidden with no play this
        week or with the setting off; A opens the most played game."""
        w = self.win
        week = {'start': '2026-10-26', 'minutes': 250.0, 'sessions': 4,
                'days': [{'date': (datetime(2026, 10, 26) + timedelta(days=i)).date().isoformat(),
                          'minutes': m}
                         for i, m in enumerate((60, 0, 90, 100, 0, 0, 0))],
                'games': [{'slug': 'alpha', 'name': 'Alpha', 'minutes': 190},
                          {'slug': 'steam-1', 'name': 'Beta', 'minutes': 60}]}
        hist = {'periods': {'today': '2026-10-29', 'week': week, 'current_streak': 2}}
        calls = []

        def fake(args, cb, *a, **k):
            calls.append((args, k.get('ttl')))
            cb(hist, '')
        with mock.patch('nexus.gui.window.cli_json', fake):
            w.activateWindow()
            w.set_theatre(True)
            QApplication.processEvents()
            th = w.theatre
            self.assertIn((['--history', '--json'], 60), calls)
            self.assertTrue(th.week_row.isVisibleTo(th))
            titles = [th.rows.itemAt(i).widget() for i in range(th.rows.count())]
            self.assertEqual(titles.index(th.week_row), 1)          # after Jump back in
            self.assertEqual(titles[0].title, "Jump back in")
            card = th.week_card
            self.assertEqual(card.days.text(), "3 days  ·  2-day streak")
            self.assertIn("Alpha", card.top.text())
            self.assertEqual(card.bars.highlight, {3})                # today, Thursday
            th.set_games([g for g in w._games if not g.get('hidden')])   # kept across a refill
            self.assertTrue(th.week_row.isVisibleTo(th))
            self.assertEqual([th.rows.itemAt(i).widget() for i in range(th.rows.count())]
                             .index(th.week_row), 1)
            card.setFocus()
            QApplication.processEvents()
            w._update_hints()
            self.assertEqual(w.hints._shown[1][0], ('a', 'Open Alpha'))
            self._press(Qt.Key.Key_Return, card)
            self.assertTrue(th.details.isVisible())
            self.assertEqual(th.details.game['slug'], 'alpha')
            th.close_game()
            # One streak day: no streak; nothing this week: hidden; off: hidden.
            hist['periods']['current_streak'] = 1
            w._feed_theatre_week()
            self.assertEqual(card.days.text(), "3 days")
            card.setFocus()
            hist['periods']['week'] = {**week, 'minutes': 0,
                                       'days': [{**d, 'minutes': 0} for d in week['days']]}
            w._feed_theatre_week(ttl=0)
            self.assertFalse(th.week_row.isVisibleTo(th))
            self.assertIsNot(QApplication.focusWidget(), card)      # focus moved first
            hist['periods']['week'] = week
            w._theatre_setting('week_home', False)
            self.assertFalse(th.week_row.isVisibleTo(th))
            w._theatre_setting('week_home', True)
            self.assertTrue(th.week_row.isVisibleTo(th))
            w.set_theatre(False)

    def test_theatre_insight_cards_on_home(self):
        """w-144: On this day, Game of the day and Next milestones join Your
        week on the Ribbon's Home from the insights answer; the setting off
        takes them away; A opens the game."""
        from nexus.gui import ribbon_model
        w = self.win
        g = w._games[0]
        data = {'v': 1, 'today': '2026-11-16',
                'on_this_day': [{'slug': g['slug'], 'name': 'X', 'years_ago': 1,
                                 'date': '2025-11-15', 'minutes': 90.0}],
                'daily': {'slug': g['slug'], 'reason': 'pick', 'years': None},
                'milestones': [{'kind': 'hours', 'slug': g['slug'], 'name': 'X',
                                'have': 9.0, 'goal': 10}]}
        asked = []

        def fake(args, cb, *a, **k):
            asked.append((args, k.get('ttl')))
            cb(data if args == ['--insights', '--json'] else {}, '')

        def home_keys():
            cats = ribbon_model.categories(w.theatre._ribbon_feed())
            return [it.key for c in cats if c.key == 'home' for it in c.items
                    if it.key.startswith('card:')]
        with mock.patch('nexus.gui.window.cli_json', fake):
            w.activateWindow()
            w.set_theatre(True)
            QApplication.processEvents()
            self.assertIn((['--insights', '--json'], 300), asked)
            self.assertEqual(home_keys(), ['card:onthisday', 'card:daily', 'card:milestones'])
            w._theatre_setting('insight_home', False)
            self.assertEqual(home_keys(), [])
            w._theatre_setting('insight_home', True)
            self.assertEqual(home_keys(), ['card:onthisday', 'card:daily', 'card:milestones'])
            th = w.theatre
            item = next(it for c in ribbon_model.categories(th._ribbon_feed()) if c.key == 'home'
                        for it in c.items
                        if it.key == 'card:daily')
            with mock.patch.object(th, 'open_game') as og:
                th._ribbon_activate(item)
            self.assertEqual(og.call_args[0][0]['slug'], g['slug'])
            w.set_theatre(False)

    def test_session_band_after_a_long_session(self):
        """>= 60 s in Theatre: the page opens with SESSION ENDED, the length
        and total, Play again focused; A is ignored for a second, then plays;
        B on the band goes Home."""
        w = self.win
        w.activateWindow()
        w.set_theatre(True)
        g = w._games[0]                                     # 120 min played before
        td = w.theatre.details
        with mock.patch('nexus.gui.win_play.cli_json') as cj, \
                mock.patch.object(td, 'play') as play:          # never start a real game
            self._close_game(w, g, 61)
            self.assertIsNotNone(w._session_pending)
            w._back_from_game()
            QApplication.processEvents()
            self.assertTrue(td.isVisible())
            self.assertTrue(td.session_shown())
            self.assertEqual(td.game['slug'], g['slug'])
            self.assertIn("SESSION ENDED", td.kicker.text())
            self.assertEqual(td.session._values['session'].text(), "1 h 1 min")
            self.assertEqual(td.session._values['total'].text(), "3 h 1 min")
            self.assertFalse(td.session._values['ach_box'].isVisibleTo(td.session))
            self.assertFalse(td.actions.isVisibleTo(td))
            self.assertIs(QApplication.focusWidget(), td.session.again)
            self.assertEqual(cj.call_args[0][0], ['--achievements', 'alpha', '--json'])
            td.session.again.click()                        # inside the 1 s guard
            play.emit.assert_not_called()
            self.assertTrue(td.session_shown())
            td._shown_at -= 2
            td.session.again.click()
            play.emit.assert_called_once_with(td.game)
            self.assertFalse(td.session_shown())
            self.assertTrue(td.actions.isVisibleTo(td))
            self._close_game(w, g, 61)
            w._back_from_game()
            self.assertTrue(td.session_shown())
            w.theatre.back()                                # B: Home, the band gone
            self.assertFalse(td.isVisible())
            self.assertEqual(w.theatre.tabs.current(), 'home')
        w.set_theatre(False)

    def test_no_session_band_when_short_or_on_the_desktop(self):
        w = self.win
        w.activateWindow()
        g = w._games[1]
        w.set_theatre(True)
        with mock.patch('nexus.history.record'):
            w._apply_running({g['slug']})
            w._apply_running(set())                         # seconds: not a session
        self.assertIsNone(w._session_pending)
        self.assertFalse(w.theatre.details.session_shown())
        w.set_theatre(False)
        self._close_game(w, g, 90)                          # the desktop: nothing
        self.assertIsNone(w._session_pending)
        self.assertFalse(w.theatre.details.isVisible())

    def test_session_band_waits_for_the_quick_menu(self):
        w = self.win
        w.activateWindow()
        w.set_theatre(True)
        g = w._games[0]
        td = w.theatre.details
        with mock.patch('nexus.gui.win_play.cli_json'):
            self._close_game(w, g, 30)
            w.toggle_quick()
            w._back_from_game()                             # menu open: the band waits
            self.assertFalse(td.session_shown())
            self.assertIsNotNone(w._session_pending)
            w.quick.close_menu()                            # closing it brings the band
            self.assertTrue(td.session_shown())
            self.assertIsNone(w._session_pending)
            w.theatre.go_home()
            self._close_game(w, g, 30)
            w.set_theatre(False)                            # left Theatre: dropped
            self.assertFalse(w._show_session())
            self.assertIsNone(w._session_pending)
        w.set_theatre(False)

    def test_session_band_achievements(self):
        """Only unlocks since the session began (a minute of slack) count; the
        line shows only with at least one; chips need a tall page."""
        w = self.win
        w.activateWindow()
        w.set_theatre(True)
        g = w._games[1]                                     # a Steam game
        td = w.theatre.details
        with mock.patch('nexus.gui.win_play.cli_json') as cj:
            self._close_game(w, g, 45)
            t0 = w._session_pending['t0']
            w._back_from_game()
            self.assertEqual(cj.call_args[0][0], ['--achievements', '1', '--json'])
            cb = cj.call_args[0][1]
            ts = t0.timestamp()
            cb({'items': [{'unlocked': False, 'time': 0}, {'unlocked': True, 'time': ts - 3600}]},
               None)
            self.assertFalse(td.session._values['ach_box'].isVisibleTo(td.session))
            items = [{'unlocked': True, 'time': ts + 60 * i, 'title': f"A{i}", 'desc': 'd'}
                     for i in range(5)] + [{'unlocked': True, 'time': ts - 30, 'title': 'early'}]
            cb({'items': items}, None)
            self.assertTrue(td.session._values['ach_box'].isVisibleTo(td.session))
            self.assertEqual(td.session._values['ach'].text(), "6")
            td.session.set_achievements(nx.session_unlocks(items, t0), True)
            self.assertEqual(td.session.chips.count() - 1, 3)       # three, and a stretch
            td.session.set_achievements(nx.session_unlocks(items, t0), False)
            self.assertEqual(td.session.chips.count() - 1, 0)
        w.set_theatre(False)

    def test_theatre_tabs_hide_and_cycle(self):
        """Home, Library, Discover, Downloads; LB/RB skip the hidden ones and
        wrap; a tab that goes away sends you Home; View no longer cycles."""
        w = self.win
        w.activateWindow()
        w.set_theatre(True)
        th = w.theatre
        keys = lambda: [k for k in th.tabs.keys() if not th.tabs.item(k).isHidden()]  # noqa: E731
        th.sync_tabs(True, True)
        self.assertEqual(keys(), ['home', 'library', 'discover', 'downloads'])
        th.cycle_tab(1)
        self.assertEqual(th.tabs.current(), 'library')
        th.cycle_tab(-1)
        th.cycle_tab(-1)                                    # wraps to the last
        self.assertEqual(th.tabs.current(), 'downloads')
        self.assertIs(th.pages.currentWidget(), th.downloads_page)
        th.sync_tabs(True, False)                           # repack features off, here
        self.assertEqual(th.tabs.current(), 'home')
        th.cycle_tab(-1)
        self.assertEqual(th.tabs.current(), 'discover')     # Downloads skipped
        th.sync_tabs(False, False)
        self.assertEqual(keys(), ['home', 'library'])
        th.cycle_tab(1)
        th.cycle_tab(1)
        self.assertEqual(th.tabs.current(), 'home')
        th.tabs.set_current('library', emit=True)
        w._pad_action('view')                               # opens Sort & filter, no tab change
        self.assertEqual(th.tabs.current(), 'library')
        self.assertTrue(w.theatre_sheet.isVisible())
        w._pad_action('view')                               # View closes it again
        self.assertFalse(w.theatre_sheet.isVisible())
        th.tabs.set_current('home', emit=True)
        w._pad_action('view')                               # nothing on Home
        self.assertFalse(w.theatre_sheet.isVisible())
        self.assertEqual(th.tabs.current(), 'home')
        w.set_theatre(False)

    def test_theatre_tab_gates_follow_settings(self):
        w = self.win
        w.config = {**w.config, 'news': False, 'gamedb_enabled': False, 'repacks': False}
        w._sync_theatre_tabs()
        th = w.theatre
        self.assertFalse(th.tabs.item('discover').isHidden())      # Free to claim is always there
        self.assertTrue(th.tabs.item('downloads').isHidden())
        w.config = {**w.config, 'gamedb_enabled': True, 'repacks': True}
        w._sync_theatre_tabs()
        self.assertFalse(th.tabs.item('discover').isHidden())
        self.assertFalse(th.tabs.item('downloads').isHidden())

    def _downloads(self, w, torrents=(), jobs=()):
        w._mine_torrents = list(torrents)
        w.jobs.jobs[:] = list(jobs)
        w._feed_theatre_downloads()

    def test_theatre_downloads_tab_rows_empty_and_focus(self):
        w = self.win
        w.activateWindow()
        w.set_theatre(True)
        th = w.theatre
        page = th.downloads_page
        self._downloads(w, [
            {'hash': 'h1', 'name': 'Repack', 'tracked': True, 'percent': 40, 'eta': 600},
            {'hash': 'h3', 'name': 'Finished', 'tracked': True, 'done': True, 'path': '/p'}])
        th.tabs.set_current('downloads', emit=True)
        QApplication.processEvents()
        QApplication.processEvents()
        self.assertEqual(list(page.rows), ['torrent:h3', 'torrent:h1'])      # ready first
        self.assertFalse(page.empty.isVisibleTo(page))
        self.assertTrue(page.heads['ready'].isVisibleTo(page))
        self.assertTrue(page.heads['progress'].isVisibleTo(page))
        self.assertFalse(page.heads['queue'].isVisibleTo(page))
        self.assertIs(QApplication.focusWidget(), page.rows['torrent:h3'])
        page.rows['torrent:h1'].setFocus()
        self._downloads(w, [{'hash': 'h1', 'name': 'Repack', 'tracked': True, 'percent': 55}])
        self.assertIs(page.rows['torrent:h1'], page.first_row())             # reused, not rebuilt
        self.assertIn('55%', page.rows['torrent:h1'].big.text())
        self.assertNotIn('torrent:h3', page.rows)
        self.assertIs(QApplication.focusWidget(), page.rows['torrent:h1'])   # focus stayed
        self._downloads(w)
        self.assertTrue(page.empty.isVisibleTo(page))
        self.assertEqual(page.rows, {})
        w.set_theatre(False)

    def test_theatre_download_options_and_stop_confirm(self):
        w = self.win
        w.activateWindow()
        w.set_theatre(True)
        th, sheet = w.theatre, w.theatre_sheet
        sent = []
        self._downloads(w, [{'hash': 'h1', 'name': 'Repack', 'tracked': True, 'percent': 40}])
        th.tabs.set_current('downloads', emit=True)
        QApplication.processEvents()
        QApplication.processEvents()
        row = th.downloads_page.rows['torrent:h1']
        names = lambda: [b.text() for b in sheet.findChildren(QPushButton) if b.isVisible()]  # noqa: E731
        with mock.patch.object(w, '_torrent_send', lambda *a: sent.append(a)):
            row.action.emit('options', row.r)                  # X
            self.assertEqual(names(), ["Pause", "Stop…"])
            next(b for b in sheet.findChildren(QPushButton) if b.text() == "Stop…").click()
            QApplication.processEvents()
            self.assertEqual(names(), ["Keep downloading", "Stop and delete what's downloaded",
                                       "Stop, keep the files"])
            self.assertEqual(QApplication.focusWidget().text(), "Keep downloading")
            self.assertEqual(sent, [])
            next(b for b in sheet.findChildren(QPushButton)
                 if b.text() == "Stop and delete what's downloaded").click()
            self.assertEqual(sent, [('remove', ['h1'], True)])
            row.action.emit('pause', row.r)                    # A
            self.assertEqual(sent[-1], ('pause', ['h1'], False))
        # An install: queued ones can move; an elevated one cannot be stopped.
        a = nx.Job(['x'], "Installing A", 'a', 'install', 'A')
        b = nx.Job(['x'], "Installing B", 'b', 'install', 'B')
        run = nx.Job(['x'], "Installing R", 'r', 'install', 'R')
        run.state, run.elevated = 'running', True
        self._downloads(w, jobs=[run, a, b])
        rows = th.downloads_page.rows
        rows[f'job:{id(b)}'].action.emit('options', rows[f'job:{id(b)}'].r)
        self.assertEqual(names(), ["Move up", "Remove from the queue"])
        next(x for x in sheet.findChildren(QPushButton) if x.text() == "Move up").click()
        self.assertEqual(w.jobs.queued_installs(), [b, a])
        sheet.close_sheet()
        rows = th.downloads_page.rows
        rows[f'job:{id(run)}'].action.emit('options', rows[f'job:{id(run)}'].r)
        self.assertEqual(names(), [])                          # no Stop: the reason shows instead
        self.assertTrue(sheet.isVisible() is False or "administrator" in " ".join(
            lab.text() for lab in sheet.findChildren(QLabel)))
        sheet.close_sheet()
        w.jobs.jobs.clear()
        w.set_theatre(False)

    def test_theatre_download_row_has_the_track_and_routes_card_actions(self):
        from nexus import pipeline
        w = self.win
        w.activateWindow()
        w.set_theatre(True)
        th, sheet = w.theatre, w.theatre_sheet
        raw = [{'hash': 'h1', 'name': 'Repack', 'title': 'Repack', 'slug': 'repack',
                'tracked': True, 'percent': 40.0, 'size': 4 << 30, 'repack_bytes': 4 << 30,
                'eta': 600, 'rate': 5e6},
               {'hash': 'h3', 'name': 'Finished', 'title': 'Finished', 'slug': 'finished',
                'tracked': True, 'done': True, 'percent': 100.0, 'path': '/p', 'size': 1 << 30}]
        w.downloads.data = {'torrents': raw,
                            'pipeline': pipeline.cards(raw, {}, time.time(), set())}
        self._downloads(w, raw)
        th.tabs.set_current('downloads', emit=True)
        QApplication.processEvents()
        rows = th.downloads_page.rows
        row = rows['torrent:h1']
        self.assertEqual(row.r['kind'], 'card')
        self.assertTrue(row.track.isVisibleTo(row))
        self.assertFalse(row.bar.isVisibleTo(row))
        self.assertEqual(len(row.track.segments()), 4)
        self.assertEqual(row.track.scale, nx.THEATRE_SCALE)
        row.grab()                                           # paints without a qFatal
        names = lambda: [b.text() for b in sheet.findChildren(QPushButton) if b.isVisible()]  # noqa: E731
        sent, acted = [], []
        with mock.patch.object(w, '_torrent_send', lambda *a: sent.append(a)), \
                mock.patch.object(w, '_pipeline_action', lambda *a: acted.append(a)):
            row.action.emit('pause', row.r)
            self.assertEqual(sent, [('pause', ['h1'], False)])
            row.action.emit('options', row.r)
            self.assertEqual(names(), ["Pause", "Stop…"])
            sheet.close_sheet()
            rows['torrent:h3'].action.emit('install', rows['torrent:h3'].r)
            self.assertEqual([a[0] for a in acted], ['install'])
            self.assertEqual(acted[0][1]['hash'], 'h3')
        # without a card the row is the plain one: no track
        w.downloads.data = {'torrents': raw}
        self._downloads(w, raw)
        self.assertFalse(th.downloads_page.rows['torrent:h1'].track.isVisibleTo(row))
        self.assertTrue(th.downloads_page.rows['torrent:h1'].bar.isVisibleTo(row))
        w.set_theatre(False)

    def test_card_options_keep_queue_controls_and_never_fail_silently(self):
        from nexus import pipeline
        w = self.win
        w.activateWindow()
        w.set_theatre(True)
        th, sheet = w.theatre, w.theatre_sheet
        raw = [{'hash': 'h3', 'name': 'Finished', 'title': 'Finished', 'slug': 'finished',
                'tracked': True, 'done': True, 'percent': 100.0, 'path': '/p', 'size': 1 << 30},
               {'hash': 'h4', 'name': 'Done', 'title': 'Done', 'slug': 'nolib', 'tracked': True,
                'done': True, 'percent': 100.0, 'installed': True,
                'installed_at': time.strftime('%Y-%m-%dT%H:%M:%S')}]
        w.downloads.data = {'torrents': raw,
                            'pipeline': pipeline.cards(raw, {}, time.time(), set())}
        blocker = nx.Job(['x'], "Installing B", 'b', 'install', 'B')
        mine = nx.Job(['x', '--from-torrent', 'h3'], "Installing Finished", 'finished', 'install',
                      'Finished')
        other = nx.Job(['x'], "Installing O", 'o', 'install', 'O')
        for j in (blocker, mine, other):
            j.state = 'queued'
        self._downloads(w, raw, [blocker, mine, other])
        names = lambda: [b.text() for b in sheet.findChildren(QPushButton) if b.isVisible()]  # noqa: E731
        row = th.downloads_page.rows['torrent:h3']
        with mock.patch.object(w, '_install_download') as inst, \
                mock.patch.object(w, '_pipeline_action') as acted:
            row.action.emit('install', row.r)               # A: it is already waiting
            inst.assert_not_called()
            acted.assert_not_called()
            self.assertEqual(names(), ["Move up", "Move down", "Remove from the queue"])
            sheet.close_sheet()
        toasts = []
        with mock.patch.object(w, 'toast', lambda *a, **k: toasts.append(a)):
            r4 = th.downloads_page.rows['torrent:h4']
            r4.action.emit('show', r4.r)                    # not in the library
        self.assertEqual(len(toasts), 1)
        w.jobs.jobs.clear()
        w.downloads.data = {}
        w.set_theatre(False)

    def test_theatre_moment_banner_never_takes_focus(self):
        w = self.win
        w.activateWindow()
        w.set_theatre(True)
        th = w.theatre
        g = w._games[0]
        th.hero.btn.setFocus()
        QApplication.processEvents()
        before = QApplication.focusWidget()
        th.moment("Alpha is ready to play", g, 'game:alpha')
        QApplication.processEvents()
        self.assertTrue(th.moment_banner.isVisible())
        self.assertIs(QApplication.focusWidget(), before)      # A in flight can't hit it
        w._update_hints()
        self.assertIn("Show Alpha", [t for _b, t in w.hints._shown[1]])
        w._pad_action('view')                                  # View: the game's page
        self.assertFalse(th.moment_banner.isVisible())
        self.assertTrue(th.details.isVisible())
        self.assertEqual(th.details.game['slug'], 'alpha')
        th.close_game()
        th.moment("Repack is ready to install", None, 'torrent:h3')
        w._pad_action('view')                                  # no game: the Downloads tab
        self.assertEqual(th.tabs.current(), 'downloads')
        th.moment("x", g, None)
        th.moment_banner._timer.stop()
        th.moment_banner.dismiss()                             # what the 10 s timer does
        self.assertFalse(th.moment_banner.isVisible())
        w.set_theatre(False)

    def store_job(self, spec, slug='', state='running'):
        job = nx.Job([*nx.CLI, '--store-install', spec, '--yes', '--log'],
                     "Installing X", slug or None, 'install', 'X')
        job.state = state
        return job

    def test_same_store_install_is_refused_other_game_queues(self):
        w = self.win
        submitted, toasts = [], []
        running = self.store_job('gog:1000001')
        with mock.patch.object(w.jobs, 'jobs', [running]), \
                mock.patch.object(w.jobs, 'submit', submitted.append), \
                mock.patch.object(w, 'toast', lambda text, *a, **k: toasts.append(text)), \
                mock.patch.object(nx.win_downloads, 'has', lambda name: True):
            w._start_install([*nx.CLI, '--store-install', 'gog:1000001', '--yes'], 'One', '')
            self.assertEqual(submitted, [])
            self.assertIn("One is already being installed.", toasts)
            w._start_install([*nx.CLI, '--store-install', 'gog:1000002', '--yes'], 'Two', '')
            self.assertEqual([nx.cli_args(j.argv)[:2] for j in submitted],
                             [['--store-install', 'gog:1000002']])

    STORE_GAME = {'slug': 'sample-bento', 'display_name': 'Sample Bento', 'source': 'nexus',
                  'installed': True, 'launcher': '/x', 'store': 'gog', 'store_id': '1000002',
                  'store_spec': 'gog:1000002',
                  'store_update': {'build': '4444', 'version': '2.54'}}

    def test_store_update_action_queues_update(self):
        w = self.win
        started = []
        with mock.patch.object(w, '_start_install', lambda cmd, name, slug='':
                               started.append((nx.cli_args(cmd), name, slug))):
            w.on_game_action('install-update', dict(self.STORE_GAME))
        self.assertEqual(started, [(['--store-update', 'gog:1000002', '--yes', '--log',
                                     '--defer-steam'], 'Sample Bento', 'sample-bento')])

    def test_verify_files_runs_store_verify(self):
        w = self.win
        ran = []
        with mock.patch.object(w, 'run', lambda argv, *a, **k: ran.append((argv, a))):
            w.on_game_action('verify-files', dict(self.STORE_GAME))
        self.assertEqual([r[0] for r in ran], [['--store-verify', 'gog:1000002']])
        self.assertIn('Sample Bento', ran[0][1][0])

    def test_one_store_game_one_job_whichever_flag(self):
        from nexus.gui.win_downloads import install_source, store_spec
        for flag in ('--store-install', '--store-update', '--store-verify'):
            argv = [*nx.CLI, flag, 'gog:1000002', '--yes']
            self.assertEqual(install_source(argv), ['store', 'gog:1000002'], flag)
            self.assertEqual(store_spec(argv), 'gog:1000002', flag)
        self.assertEqual(install_source([*nx.CLI, '/repacks/Game', '--yes']), ['/repacks/Game'])
        w = self.win
        toasts, submitted = [], []
        running = self.store_job('gog:1000002')
        with mock.patch.object(w.jobs, 'jobs', [running]), \
                mock.patch.object(w.jobs, 'submit', submitted.append), \
                mock.patch.object(w, 'toast', lambda text, *a, **k: toasts.append(text)), \
                mock.patch.object(nx.win_downloads, 'has', lambda name: True):
            w._start_install([*nx.CLI, '--store-update', 'gog:1000002', '--yes'], 'One', '')
        self.assertEqual((submitted, toasts), ([], ["One is already being installed."]))

    def test_store_update_card_retry(self):
        w = self.win
        started = []
        card = {**__import__('nexus.pipeline', fromlist=['x']).waiting_card('gog:1000002', 'SB',
                                                                          'sample-bento'),
                'state': 'failed', 'reason': 'error'}
        with mock.patch.object(w, '_start_install', lambda cmd, name, slug='':
                               started.append((nx.cli_args(cmd), name, slug))), \
                mock.patch.object(w, '_poll_torrents', lambda: None):
            w._store_install(card)                                  # an install: as before
            w._store_install({**card, 'update': True})              # a cut update: finished
        self.assertEqual(started, [
            (['--store-install', 'gog:1000002', '--yes', '--log', '--defer-steam'],
             'SB', 'sample-bento'),
            (['--store-update', 'gog:1000002', '--yes', '--log', '--defer-steam'],
             'SB', 'sample-bento')])

    def test_store_update_toasts(self):
        w = self.win
        shown = []
        for flag in ('--store-update', '--store-verify'):
            job = self.store_job('gog:1000001', state='failed')
            job.argv = [*nx.CLI, flag, 'gog:1000001', '--yes']
            with mock.patch.object(w, 'toast', lambda text, kind, actions, *a: shown.append(
                    [label for label, _fn in actions or ()])), \
                    mock.patch.object(w, '_poll_torrents', lambda: None):
                w._install_followups(job)
        self.assertEqual(shown, [["Retry", "Show log"]] * 2)
        job = self.store_job('gog:1000001', state='done')
        job.argv = [*nx.CLI, '--store-update', 'gog:1000001', '--yes']
        job.events = {'installed': {'slug': 'x', 'update': True, 'version': '2.54'}}
        texts = []
        with mock.patch.object(w, 'toast', lambda text, *a, **k: texts.append(text)), \
                mock.patch.object(w, '_poll_torrents', lambda: None):
            w._install_followups(job)
        self.assertEqual(texts, ["X updated to 2.54"])

    def test_store_failure_toast_has_no_verify(self):
        w = self.win
        job = self.store_job('gog:1000001', state='failed')
        shown = []
        with mock.patch.object(w, 'toast', lambda text, kind, actions, *a: shown.append(
                [label for label, _fn in actions or ()])):
            w._install_followups(job)
            job.argv = [*nx.CLI, '/repacks/Game', '--yes']
            w._install_followups(job)
        self.assertEqual(shown[0], ["Retry", "Show log"])
        self.assertIn("Verify & retry", shown[1])

    def test_owned_gog_install_queues_a_store_install(self):
        w = self.win
        game = {'slug': 'gog-1000001', 'display_name': 'Sample Lantern', 'source': 'gog',
                'app_name': '1000001', 'installed': False,
                'install_url': 'https://www.gog.com/en/game/sample_lantern'}
        started, ran, asked = [], [], []

        def versions(argv, cb, *a, **k):
            asked.append(argv)
            cb({'choice': 'linux', 'platforms': []}, '')
        with mock.patch.object(w, '_start_install', lambda cmd, name, slug='':
                               started.append((nx.cli_args(cmd), name, slug))), \
                mock.patch.object(w, '_poll_torrents', lambda: None), \
                mock.patch.object(w, 'run', lambda argv, *a, **k: ran.append(argv)), \
                mock.patch.object(w, 'toast'), \
                patch_gui('cli_json', versions):
            with mock.patch.object(nx.win_downloads, 'has', lambda name: True):
                w._request_install(dict(game))
            self.assertEqual(asked, [['--store-install', 'gog:1000001', '--dry-run', '--json']])
            self.assertEqual(started, [(['--store-install', 'gog:1000001', '--yes', '--log',
                                         '--defer-steam'], 'Sample Lantern', 'gog-1000001')])
            self.assertEqual(ran, [])
            with mock.patch.object(nx.win_downloads, 'has',
                                   lambda name: name not in ('proton', 'native_games')):
                w._request_install(dict(game))          # Windows installs it too (w-210)
            self.assertEqual(ran, [])
            self.assertEqual(len(started), 2)

    def test_gog_install_on_windows_queues_store_install(self):
        w = self.win
        galaxy = 'goggalaxy://openGameView/1000001'
        game = {**self.GOG_LANTERN, 'install_url': galaxy}
        started, ran, asked = [], [], []
        with mock.patch.object(w, '_start_install', lambda cmd, name, slug='':
                               started.append(nx.cli_args(cmd))), \
                mock.patch.object(w, '_poll_torrents', lambda: None), \
                mock.patch.object(w, 'run', lambda argv, *a, **k: ran.append(argv)), \
                mock.patch.object(w, 'toast'), \
                patch_gui('cli_json', lambda argv, *a, **k: asked.append(argv)), \
                mock.patch.object(nx.win_downloads, 'has',
                                  lambda name: name not in ('proton', 'native_games')):
            w._request_install(dict(game))
            self.assertEqual(started, [['--store-install', 'gog:1000001', '--yes', '--log',
                                        '--defer-steam']])
            self.assertEqual((ran, asked), ([], []))         # no versions to ask about
            no_id = {k: v for k, v in game.items() if k != 'app_name'}
            w._request_install(no_id)                       # not ours to install: Galaxy
        self.assertEqual(ran, [['--open-url', galaxy]])
        self.assertEqual(len(started), 1)

    def test_gog_galaxy_is_a_second_action(self):
        galaxy = 'goggalaxy://openGameView/1000001'
        game = {**self.GOG_LANTERN, 'install_url': galaxy}
        acts = [(a.key, a.label) for a in nx.game_actions(game)]
        self.assertEqual(acts[0][0], 'launch')
        self.assertIn(('gog-galaxy', "Open in GOG Galaxy"), acts)
        self.assertEqual(nx.action_glyph(next(a for a in nx.game_actions(game)
                                              if a.key == 'gog-galaxy')), nx.G['external'])
        for other in (self.GOG_LANTERN, {**game, 'installed': True},
                      {**game, 'source': 'steam'}):
            self.assertNotIn('gog-galaxy', [a.key for a in nx.game_actions(other)])
        ran = []
        with mock.patch.object(self.win, 'run', lambda argv, *a, **k: ran.append(argv)):
            self.win.on_game_action('gog-galaxy', dict(game))
        self.assertEqual(ran, [['--open-url', galaxy]])

    EPIC_KESTREL = {'slug': 'epic-Kestrel', 'display_name': 'Kestrel Run', 'source': 'epic',
                    'app_name': 'Kestrel', 'installed': False,
                    'install_url': 'com.epicgames.launcher://apps/nsk%3Aitemk%3AKestrel'
                                   '?action=install',
                    'epic': {'ns': 'nsk', 'item': 'itemk', 'app': 'Kestrel', 'third_party': ''}}

    def test_epic_install_on_windows(self):
        """The Windows edition installs an owned Epic game itself too: the
        w-232 "install it in the launcher" toast is gone."""
        w = self.win
        started, ran, toasts = [], [], []
        with mock.patch.object(w, '_start_install', lambda cmd, name, slug='':
                               started.append((nx.cli_args(cmd), name, slug))), \
                mock.patch.object(w, '_poll_torrents', lambda: None), \
                mock.patch.object(w, 'run', lambda argv, *a, **k: ran.append(argv)), \
                mock.patch.object(w, 'toast', lambda text, *a, **k: toasts.append(text)), \
                mock.patch.object(nx.win_downloads, 'has',
                                  lambda name: name not in ('proton', 'native_games')):
            w._request_install(dict(self.EPIC_KESTREL))
        self.assertEqual(started, [(['--store-install', 'epic:Kestrel', '--yes', '--log',
                                     '--defer-steam'], 'Kestrel Run', 'epic-Kestrel')])
        self.assertEqual((ran, toasts), ([], []))

    def test_epic_egl_second_action(self):
        from nexus.cli import running
        game = self.EPIC_KESTREL
        acts = [(a.key, a.label) for a in nx.game_actions(game)]
        self.assertEqual(acts[0][0], 'launch')
        self.assertIn(('epic-launcher', "Open in Epic Games Launcher"), acts)
        self.assertEqual(nx.action_glyph(next(a for a in nx.game_actions(game)
                                              if a.key == 'epic-launcher')), nx.G['external'])
        store_page = {**game, 'install_url': 'https://store.epicgames.com/browse?q=Kestrel'}
        for other in (store_page, {**game, 'installed': True}, {**game, 'source': 'gog'}):
            self.assertNotIn('epic-launcher', [a.key for a in nx.game_actions(other)])
        ran = []
        with mock.patch.object(self.win, 'run', lambda argv, *a, **k: ran.append(argv)):
            self.win.on_game_action('epic-launcher', dict(game))
            self.win.on_game_action('epic-launcher', dict(store_page))   # not the launcher's: nothing
        self.assertEqual(ran, [['--open-url', game['install_url']]])
        self.assertTrue(running._OPEN_URL_RE.match(game['install_url']))   # the CLI opens it

    def test_store_update_offered_without_proton(self):
        from nexus import features
        with mock.patch.object(features, 'FEATURES', frozenset(features.WINDOWS)):
            acts = {a.key: a for a in nx.game_actions(dict(self.STORE_GAME))}
        self.assertEqual(acts['install-update'].label, "Update to 2.54")
        self.assertIn('verify-files', acts)

    def test_store_done_toast_says_redists_skipped_and_no_trash(self):
        w = self.win
        shown = []
        for skipped in (['DirectX 9.0c', 'ISI'], []):
            job = self.store_job('gog:1000002', 'sample-bento', state='done')
            job.events = {'installed': {'slug': 'sample-bento', 'name': 'X',
                                        'source': 'gog:1000002', 'repack_trashed': False,
                                        'skipped': skipped}}
            with mock.patch.object(w, 'toast', lambda text, kind, actions, *a: shown.append(
                    (text, [label for label, _fn in actions or ()]))), \
                    mock.patch.object(w, '_poll_torrents', lambda: None):
                w._install_followups(job)
        self.assertEqual(shown, [("X is installed (redistributables skipped)", ["Play"]),
                                 ("X is installed", ["Play"])])

    def test_store_done_toast_names_the_owned_dlc_left_out(self):
        w = self.win
        shown = []
        dlc = [{'id': str(i), 'name': f'Pack {i}'} for i in range(5)]
        for left in (dlc[:2], dlc, []):
            job = self.store_job('gog:1000002', 'sample-bento', state='done')
            job.events = {'installed': {'slug': 'sample-bento', 'name': 'X',
                                        'source': 'gog:1000002', 'repack_trashed': False,
                                        'skipped': [], 'dlc_left_out': left}}
            with mock.patch.object(w, 'toast', lambda text, kind, actions, *a: shown.append(text)), \
                    mock.patch.object(w, '_poll_torrents', lambda: None):
                w._install_followups(job)
        self.assertEqual(shown, ["X is installed (owned DLC not installed: Pack 0, Pack 1)",
                                 "X is installed (owned DLC not installed: Pack 0, Pack 1, "
                                 "Pack 2 and 2 more)",
                                 "X is installed"])

    GOG_LANTERN = {'slug': 'gog-1000001', 'display_name': 'Sample Lantern', 'source': 'gog',
                   'app_name': '1000001', 'installed': False,
                   'install_url': 'https://www.gog.com/en/game/sample_lantern'}

    def gog_install(self, answer, config=None):
        """Install pressed on the owned GOG game with the CLI's dry run
        answering `answer`; returns (queued argv, asked argv, sheet choices,
        toasts)."""
        w = self.win
        started, asked, toasts = [], [], []
        if config is not None:
            w.config = {**w.config, **config}

        def cli(argv, cb, *a, **k):
            asked.append(argv)
            cb(answer, '')
        with mock.patch.object(w, '_start_install', lambda cmd, name, slug='':
                               started.append(nx.cli_args(cmd))), \
                mock.patch.object(w, '_poll_torrents', lambda: None), \
                mock.patch.object(w, 'toast', lambda text, *a, **k: toasts.append(text)), \
                mock.patch.object(nx.win_downloads, 'has', lambda name: True), \
                patch_gui('cli_json', cli):
            w._request_install(dict(self.GOG_LANTERN))
        return started, asked, toasts

    def sheet_buttons(self):
        from PyQt6.QtWidgets import QPushButton
        return [b for b in self.win.sheet.findChildren(QPushButton) if b.isVisible()]

    def test_gog_older_native_asks(self):
        w = self.win
        w.show()
        started, asked, toasts = self.gog_install({
            'choice': 'ask', 'platforms': [{'platform': 'linux', 'version': '2.50'},
                                           {'platform': 'windows', 'version': '2.54'}]})
        self.assertEqual(started, [])                          # nothing queued until picked
        self.assertIn("Checking GOG's versions", toasts)
        QApplication.processEvents()
        texts = [b.text() for b in self.sheet_buttons()]
        self.assertTrue(any("Linux version 2.50 (older)" in t for t in texts), texts)
        self.assertTrue(any("Windows version 2.54 (runs through Proton)" in t for t in texts),
                        texts)
        for t in texts:
            self.assertNotIn('epack', t)
        w.sheet.close_sheet()

    def test_gog_native_queues_platform(self):
        w = self.win
        w.show()
        for button, want in (("Linux version", 'linux'), ("Windows version", 'windows')):
            with self.subTest(want):
                started, _asked, _t = self.gog_install({
                    'choice': 'ask', 'platforms': [{'platform': 'linux', 'version': '2.50'},
                                                   {'platform': 'windows', 'version': '2.54'}]})
                QApplication.processEvents()
                pick = next(b for b in self.sheet_buttons() if b.text().startswith(button)
                            or button in b.text())
                with mock.patch.object(w, '_start_install', lambda cmd, name, slug='':
                                       started.append(nx.cli_args(cmd))), \
                        mock.patch.object(w, '_poll_torrents', lambda: None):
                    pick.click()
                self.assertEqual(started, [['--store-install', 'gog:1000001', '--yes', '--log',
                                            '--defer-steam', '--platform', want]])
                w.sheet.close_sheet()

    def test_gog_install_without_a_question_just_queues(self):
        for answer, config in (({'choice': 'linux'}, None), ({'choice': 'windows'}, None),
                               (None, None)):
            started, asked, _t = self.gog_install(answer, config)
            self.assertEqual(started, [['--store-install', 'gog:1000001', '--yes', '--log',
                                        '--defer-steam']])
            self.assertEqual(len(asked), 1)
        started, asked, _t = self.gog_install({'choice': 'ask'}, {'prefer_native': False})
        self.assertEqual((asked, len(started)), ([], 1))       # no preference: no question

    def test_epic_install_queues_store_install(self):
        # Install on an owned Epic row: Nexus installs it from Epic itself
        # (--store-install epic:APP; the row's store-page install_url is never
        # opened); a game another store manages says where to install it.
        w = self.win
        game = {'slug': 'epic-Kestrel', 'display_name': 'Kestrel Run', 'source': 'epic',
                'app_name': 'Kestrel', 'installed': False,
                'install_url': 'https://store.epicgames.com/browse?q=Kestrel%20Run',
                'epic': {'ns': 'nsk', 'item': 'itemk', 'app': 'Kestrel', 'third_party': ''}}
        self.assertTrue(nx.play_enabled(game))
        self.assertEqual(nx.play_label(game), "Install")
        started, ran, asked, toasts = [], [], [], []
        with mock.patch.object(w, '_start_install', lambda cmd, name, slug='':
                               started.append((nx.cli_args(cmd), name, slug))), \
                mock.patch.object(w, '_poll_torrents', lambda: None), \
                mock.patch.object(w, 'run', lambda argv, *a, **k: ran.append(argv)), \
                mock.patch.object(w, 'toast', lambda text, *a, **k: toasts.append(text)), \
                patch_gui('cli_json', lambda argv, *a, **k: asked.append(argv)), \
                mock.patch.object(nx.win_downloads, 'has', lambda name: True):
            w._request_install(dict(game))
            self.assertEqual(started, [(['--store-install', 'epic:Kestrel', '--yes', '--log',
                                         '--defer-steam'], 'Kestrel Run', 'epic-Kestrel')])
            self.assertEqual((ran, asked), ([], []))        # no versions to ask about
            third = {**game, 'epic': {**game['epic'], 'third_party': 'Origin'}}
            w._request_install(third)
            self.assertEqual(len(started), 1)
            self.assertEqual(ran, [])
            self.assertIn("Install Kestrel Run in the EA app", toasts[-1])

    def test_store_install_polls_without_repacks_and_shows_its_card(self):
        # Repack features off: a store install still gets its card on
        # Downloads (asked with --no-client), a waiting one first, and the
        # Downloads icon shows while a store card is there.
        import time as _t
        from nexus import pipeline
        w = self.win
        w.config = {**w.config, 'repacks': False}
        w._apply_repacks()
        self.assertTrue(w.icons[w.DOWNLOADS].isHidden())
        asked = []
        queued = self.store_job('gog:1000001', 'sample-lantern', state='queued')
        w.jobs.jobs[:] = [queued]
        w._torrent_polling = False
        with patch_gui('cli_json', lambda argv, cb, *a, **k: asked.append((argv, cb))):
            w._poll_torrents()
        self.assertEqual(asked[0][0], ['--torrents', '--all', '--json', '--no-client'])
        asked[0][1]({'torrents': [], 'client': None, 'no_client': True, 'pipeline': [],
                     'drives': []}, '')
        cards = w.downloads.data['pipeline']
        self.assertEqual([(c['key'], c['state']) for c in cards],
                         [('store:gog:1000001', 'waiting')])
        self.assertFalse(w.icons[w.DOWNLOADS].isHidden())
        self.assertEqual(w.downloads.active_count(), 1)
        self.assertTrue(w._torrent_timer.isActive())          # it moves: followed
        self.assertEqual(list(w.downloads.cards), ['store:gog:1000001'])
        self.assertFalse(w.downloads.addbox.isVisibleTo(w.downloads))   # no magnet box
        # it runs and writes its file: the real card takes over
        now = _t.time()
        real = pipeline.store_cards({'store-gog-1000001': {
            'hash': 'store-gog-1000001', 'stage': 'download', 'updated_at': now, 'pid': 1,
            'downloaded': 5, 'download_total': 10, 'title': 'Sample Lantern'}}, now, {1})
        queued.state = 'running'
        w._torrent_polling = False
        with patch_gui('cli_json', lambda argv, cb, *a, **k: cb(
                {'torrents': [], 'no_client': True, 'pipeline': real, 'drives': []}, '')):
            w._poll_torrents()
        self.assertEqual([c['state'] for c in w.downloads.data['pipeline']], ['downloading'])
        card = w.downloads.cards['store:gog:1000001']
        self.assertEqual([b for b, x in card.btns.items() if not x.isHidden()], ['stop'])
        self.assertEqual(card.source.text(), "GOG")
        # it ends: nothing moves, nothing asked any more
        queued.state = 'done'
        ended = [dict(real[0], state='failed', reason='error')]
        w._torrent_polling = False
        with patch_gui('cli_json', lambda argv, cb, *a, **k: cb(
                {'torrents': [], 'no_client': True, 'pipeline': ended, 'drives': []}, '')):
            w._poll_torrents()
        self.assertFalse(w._torrent_timer.isActive())
        self.assertFalse(w.icons[w.DOWNLOADS].isHidden())     # its Failed card is still there
        w.jobs.jobs[:] = []

    def test_cold_start_with_repacks_off_looks_once(self):
        # A store install run elsewhere (the CLI, the agent, an earlier
        # session) shows after a start with repack features off.
        w = self.win
        w.config = {**w.config, 'repacks': False}
        w.jobs.jobs[:] = []
        w.downloads.set_data({})
        w._store_checked = False
        w._torrent_polling = False
        asked = []
        with patch_gui('cli_json', lambda argv, cb, *a, **k: asked.append(argv) or cb(
                {'torrents': [], 'no_client': True, 'pipeline': [], 'drives': []}, '')):
            w._poll_torrents()
            w._poll_torrents()
        self.assertEqual(asked, [['--torrents', '--all', '--json', '--no-client']])
        self.assertFalse(w._torrent_timer.isActive())          # nothing there: no more polls

    def test_install_now_after_make_room_resumes_store_cards(self):
        from nexus import pipeline
        w = self.win
        card = dict(pipeline.waiting_card('gog:1000001', 'Sample Lantern', 'sample-lantern'),
                    state='failed', reason='disk', drives={'download': 'd1', 'install': 'd1'})
        other = dict(card, key='store:gog:2', spec='gog:2', drives={'install': 'd2'})
        w.downloads.set_data({'torrents': [], 'no_client': True, 'pipeline': [card, other],
                              'drives': []})
        w.jobs.jobs[:] = []
        self.assertEqual([c['spec'] for c in w._disk_failed('d1')], ['gog:1000001'])
        started = []
        with mock.patch.object(w, '_start_install',
                               lambda cmd, *a: started.append(nx.cli_args(cmd)[:2])), \
                mock.patch.object(w, '_poll_torrents', lambda: None):
            w._reinstall_disk('d1')
        self.assertEqual(started, [['--store-install', 'gog:1000001']])

    def test_store_cards_show_above_a_client_problem(self):
        from nexus import pipeline
        dp = self.win.downloads
        card = dict(pipeline.waiting_card('gog:1', 'Sample Lantern', 'sample-lantern'),
                    state='downloading')
        dp.set_data({'error': {'kind': 'torrent', 'message': 'no client'}, 'torrents': [],
                     'configured': False, 'pipeline': [card], 'drives': []})
        self.assertTrue(dp.scroll.isVisibleTo(dp))
        self.assertTrue(dp.empty_host.isVisibleTo(dp))          # "Connect your torrent client"
        self.assertLess(dp.outer.indexOf(dp.scroll), dp.outer.indexOf(dp.empty_host))
        dp.set_data({'torrents': [], 'no_client': True, 'pipeline': [card], 'drives': []})
        self.assertFalse(dp.empty_host.isVisibleTo(dp))         # repack features off: no nag

    def test_finished_install_is_a_banner_in_theatre_and_a_toast_on_the_desktop(self):
        w = self.win
        w.activateWindow()
        job = nx.Job(['x'], "Installing Alpha", 'alpha', 'install', 'Alpha')
        job.state = 'done'
        job.events = {'installed': {'slug': 'alpha'}}
        with mock.patch.object(w, 'toast') as toast:
            w._install_followups(job)
            toast.assert_called_once()                         # the desktop is as it was
            self.assertFalse(w.theatre.moment_banner.isVisible())
            toast.reset_mock()
            w.set_theatre(True)
            w._install_followups(job)
            toast.assert_not_called()
            self.assertTrue(w.theatre.moment_banner.isVisible())
        self.assertIn('alpha', w._ready_at)
        self._downloads(w)                                     # the ready row follows
        self.assertIn('game:alpha', w.theatre.downloads_page.rows)
        w._ready_at.clear()
        w.set_theatre(False)

    def test_downloads_tab_shows_while_something_is_ready_even_without_repacks(self):
        w = self.win
        w.config = {**w.config, 'repacks': False, 'news': True}
        w._theatre_rows = []
        w._sync_theatre_tabs()
        self.assertTrue(w.theatre.tabs.item('downloads').isHidden())
        w._ready_at['alpha'] = __import__('time').time()
        w._feed_theatre_downloads()
        self.assertFalse(w.theatre.tabs.item('downloads').isHidden())
        w._ready_at.clear()
        w._feed_theatre_downloads()
        self.assertTrue(w.theatre.tabs.item('downloads').isHidden())

    NEWS = [
        {'kind': 'steam', 'appid': 1, 'title': "Beta patch", 'source': "Steam", 'link': "https://s/1",
         'summary': "Fixes."},
        {'kind': 'feed', 'title': "Industry news", 'source': "Site", 'link': "https://n/1"},
        {'kind': 'steam', 'appid': 99, 'title': "Not yours", 'source': "Steam",
         'link': "javascript:alert(1)"}]
    DEALS = {'summary': {
        'wishlist': [
            {'appid': 5, 'title': "On sale", 'price': {'cutPct': 50, 'currentStr': "$10"}},
            {'appid': 6, 'title': "Full price", 'price': {'cutPct': 0, 'currentStr': "$20"}},
            {'appid': 1, 'title': "Beta owned", 'price': {'cutPct': 20, 'currentStr': "$8"}}],
        'upcoming': [{'appid': 7, 'title': "Soon", 'releaseDateText': "Q2 2027"}]},
        'repacks': {'5': {'slug': 'on-sale', 'title': "On sale repack", 'confidence': 'exact'}}}

    def _feed(self, w):
        from PyQt6.QtCore import QEvent
        w._feed_theatre_discover()
        QApplication.processEvents()
        QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)  # old shelves go

    def _discover(self, w, news=None, deals=None, **cfg):
        w.config = {**w.config, 'news': True, 'gamedb_enabled': True, 'repacks': True, **cfg}
        w.newspage.data = {'items': self.NEWS if news is None else news}
        w.dealspage.res = self.DEALS if deals is None else deals
        self._feed(w)
        d = w.theatre.discover
        return d, lambda: [(r.title, [c.item['title'] for c in r.tiles])
                           for r in d.findChildren(nx.ShelfRow)]

    def test_theatre_discover_shelves_order_and_gates(self):
        w = self.win
        w.activateWindow()
        w.set_theatre(True)
        d, shelves = self._discover(w)
        self.assertEqual(shelves(), [
            ("News for your games", ["Beta patch"]),
            ("On sale from your wishlist", ["On sale", "Beta owned"]),   # biggest cut first
            ("Coming soon", ["Soon"]),
            ("Latest news", ["Industry news", "Not yours"])])
        self.assertIsNone(d.setup)
        d, shelves = self._discover(w, deals={})                         # news only, no Game-db data
        self.assertEqual([t for t, _ in shelves()], ["News for your games", "Latest news"])
        d, shelves = self._discover(w, news=[], gamedb_enabled=False)    # no Game-db: the setup card
        self.assertIsNotNone(d.setup)
        self.assertEqual(shelves(), [])
        w.prefs.theatre_hide_gamedb = False
        with mock.patch.object(w.prefs, 'save'):
            d.hide_gamedb.emit()
        QApplication.processEvents()
        self.assertTrue(w.prefs.theatre_hide_gamedb)
        self.assertIsNone(w.theatre.discover.setup)                     # hidden, and stays so
        w.prefs.theatre_hide_gamedb = False
        d, shelves = self._discover(w, news=self.NEWS)
        w.config = {**w.config, 'news': False, 'gamedb_enabled': True}
        self._feed(w)                                                   # news off: deals only
        self.assertEqual([t for t, _ in shelves()],
                         ["On sale from your wishlist", "Coming soon"])
        w.set_theatre(False)

    def test_theatre_discover_first_show_refreshes(self):
        w = self.win
        w.activateWindow()
        w.set_theatre(True)
        w.config = {**w.config, 'news': True, 'gamedb_enabled': True}
        with mock.patch.object(w.newspage, 'refresh') as nr, \
                mock.patch.object(w.dealspage, 'refresh') as dr:
            w.theatre.sync_tabs(True, True)
            w.theatre.tabs.set_current('discover', emit=True)
            nr.assert_called_once()
            dr.assert_called_once()
            w.theatre.tabs.set_current('home', emit=True)
            w.config = {**w.config, 'news': False, 'gamedb_enabled': False}
            w.theatre.tabs.set_current('discover', emit=True)
            # News off: not fetched. The Deals page is always asked now (Free
            # needs no Game-db); it skips Game-db itself while that is off.
            self.assertEqual((nr.call_count, dr.call_count), (1, 2))
        w.set_theatre(False)

    def test_theatre_reader_steps_b_order_and_options(self):
        w = self.win
        w.activateWindow()
        w.set_theatre(True)
        th = w.theatre
        w.theatre.set_games(w._games)
        d, _ = self._discover(w)
        th.tabs.set_current('discover', emit=True)
        card = next(c for c in d.cards if c.kind == 'news' and c.item['title'] == "Beta patch")
        card.setFocus()
        card.activated.emit(card)                                # A: the reader
        QApplication.processEvents()
        r = th.reader
        self.assertTrue(r.isVisible())
        self.assertEqual(r.title.text(), "Beta patch")
        self.assertTrue(r.btn_game.isVisible())                  # a game you have
        self.assertEqual(r.btn_game.text(), "Show Beta")
        w._pad_action('page-next')                               # LB/RB step this shelf
        self.assertTrue(r.isVisible())
        self.assertEqual(r.index, 0)                             # a shelf of one wraps
        card2 = next(c for c in d.cards if c.item['title'] == "Industry news")
        card2.activated.emit(card2)
        w._pad_action('page-next')
        self.assertEqual(r.title.text(), "Not yours")
        self.assertFalse(r.btn_game.isVisible())                 # not in your library
        # X: https only; the javascript: link offers nothing.
        with mock.patch.object(w.theatre_sheet, 'choose') as ch:
            r.options.emit(r.item)
            ch.assert_not_called()
            w.theatre.reader_options.emit(self.NEWS[0])
            self.assertEqual([x[0] for x in ch.call_args[0][1]],
                             ["Open the article · leaves Theatre", "Copy link"])
        self.assertTrue(th.back())                               # B: the reader, before Home
        self.assertFalse(r.isVisible())
        self.assertEqual(th.tabs.current(), 'discover')
        card.activated.emit(card)
        r.btn_game.click()                                       # Show game: its page
        self.assertFalse(r.isVisible())
        self.assertEqual(th.details.game.get('appid'), 1)
        th.close_game()
        w.set_theatre(False)

    def test_theatre_deal_sheet_rows(self):
        w = self.win
        w.activateWindow()
        w.set_theatre(True)
        rows = lambda item, kind='deal': ([x[0] for x in ch.call_args[0][1]]                # noqa: E731
                                          if (w._theatre_deal(item, kind) or True) else None)
        with mock.patch.object(w.theatre_sheet, 'choose') as ch:
            w.dealspage.res = self.DEALS
            w.config = {**w.config, 'repacks': True}
            self.assertEqual(rows(self.DEALS['summary']['wishlist'][0]),
                             ["Open in Steam · leaves Theatre", "Get it", "Download only",
                              "Not this repack"])
            # Get it pressed: Starting… on its Discover card and in the sheet.
            w.dealspage.mark_pending('slug:on-sale')
            self.assertEqual(rows(self.DEALS['summary']['wishlist'][0]),
                             ["Open in Steam · leaves Theatre", "Not this repack"])
            self.assertEqual(ch.call_args[1]['sub'], "Starting…")
            w.config = {**w.config, 'news': True, 'gamedb_enabled': True}
            w._feed_theatre_discover()                 # Theatre opens: no poll needed
            card = next(c for c in w.theatre.discover.cards if c.item.get('appid') == 5)
            self.assertEqual(card.facts.text(), "Starting…")
            w.dealspage.clear_pending('slug:on-sale')
            rows(self.DEALS['summary']['wishlist'][0])
            self.assertEqual(ch.call_args[1]['sub'], "-50% · $10")
            owned = self.DEALS['summary']['wishlist'][2]                     # appid 1: in the library
            self.assertEqual(rows(owned), ["Open in Steam · leaves Theatre", "Show game"])
            w.config = {**w.config, 'repacks': False}
            self.assertEqual(rows(self.DEALS['summary']['wishlist'][0]),
                             ["Open in Steam · leaves Theatre"])
        w.set_theatre(False)

    def test_theatre_deal_sheet_offers_get_it_and_card_actions(self):
        """w-193: Get it from the couch; once on its way, its card's actions."""
        from nexus import pipeline
        w = self.win
        w.activateWindow()
        w.set_theatre(True)
        w.config = {**w.config, 'repacks': True}
        w.dealspage.res = self.DEALS
        item = self.DEALS['summary']['wishlist'][0]                    # appid 5, 'on-sale'
        asked = []
        with patch_gui('cli_json', lambda a, cb, *_x, **_k: asked.append(a)):
            w._theatre_deal(item, 'deal')
            rows = [b for b in w.theatre_sheet.findChildren(QPushButton)
                    if b.objectName() == 'SheetRow' and not b.isHidden()]
            next(b for b in rows if b.full == "Get it").click()
            QApplication.processEvents()
        self.assertEqual(asked, [['--repack-page', 'on-sale', '--json']])
        row = {'hash': 'c' * 40, 'title': 'On sale repack', 'slug': 'on-sale', 'appid': '5',
               'tracked': True, 'auto_install': True, 'percent': 30.0, 'done': False,
               'state': 'downloading', 'rate': 1 << 20, 'eta': 600, 'size': 5 << 30}
        cards = pipeline.cards([row], {}, time.time(), set())
        w.downloads.data = {'torrents': [row], 'pipeline': cards, 'drives': []}
        w._feed_deal_statuses()
        self._discover(w)                          # a rebuilt shelf keeps the statuses
        card = next(c for c in w.theatre.discover.cards if c.item.get('appid') == 5)
        self.assertTrue(card.facts.text().startswith("Downloading 30% · "))
        with mock.patch.object(w.theatre_sheet, 'choose') as ch:
            w._theatre_deal(item, 'deal')
        self.assertEqual([x[0] for x in ch.call_args[0][1]],
                         ["Open in Steam · leaves Theatre", "Pause", "Cancel…",
                          "Not this repack"])
        self.assertEqual(ch.call_args[1]['sub'], card.facts.text())
        sent = []
        with patch_gui('cli_json', lambda a, cb, *_x, **_k: sent.append(a)):
            ch.call_args[0][1][1][2]()                                  # Pause
        self.assertEqual(sent, [['--torrent-pause', 'c' * 40, '--json']])
        # Its card gone: the facts line is the price again.
        w.downloads.data = {'torrents': [], 'pipeline': [], 'drives': []}
        w._feed_deal_statuses()
        self.assertEqual(card.facts.text(), "$10")
        w.set_theatre(False)

    FREE_ITEM = {'id': 7, 'title': 'Free Quest', 'store': 'epic', 'stores': ['epic'],
                 'store_label': 'Epic', 'worth': '$19.99', 'image': None,
                 'url': 'https://www.gamerpower.com/open/7', 'ends_at': None}

    def test_discover_free_shelf_without_gamedb(self):
        from nexus.gui import theatre_discover as TD
        ctx = {'news_on': False, 'gamedb_on': False, 'free': [self.FREE_ITEM]}
        self.assertEqual([(t, k, [i['title'] for i in items])
                          for t, k, items in TD.shelves([], {}, ctx)],
                         [("Free on Epic", 'free', ["Free Quest"])])
        steam = {**self.FREE_ITEM, 'id': 8, 'title': 'Steam Thing', 'store': 'steam',
                 'stores': ['steam']}
        both = {**ctx, 'free': [steam, self.FREE_ITEM]}         # w-200: a shelf per store
        self.assertEqual([(t, [i['title'] for i in items])
                          for t, _k, items in TD.shelves([], {}, both)],
                         [("Free on Epic", ["Free Quest"]), ("Free on Steam", ["Steam Thing"])])
        self.assertEqual([t for t, _k, _i in TD.shelves([], {}, {**both,
                                                                 'free_services': ['steam']})],
                         ["Free on Steam"])
        self.assertEqual(TD.shelves([], {}, {**ctx, 'free': []}), [])
        w = self.win
        w.activateWindow()
        w.set_theatre(True)
        w.dealspage.free_res = {'items': [self.FREE_ITEM], 'fetched_at': None, 'stale': False,
                                'error': None}
        w.dealspage._free_loaded = True
        d, shelves = self._discover(w, news=[], deals={}, gamedb_enabled=False)
        self.assertEqual(shelves(), [("Free on Epic", ["Free Quest"])])
        card = d.cards[0]
        self.assertEqual((card.kind, card.facts.text()), ('free', ""))
        self.assertEqual(card.art.top_left, [("Epic", 'accent')])
        w.dealspage.free_res = {}
        w.set_theatre(False)

    def test_pad_A_on_free_opens_claim_sheet(self):
        w = self.win
        w.activateWindow()
        w.set_theatre(True)
        item = {**self.FREE_ITEM, 'ends_at': time.time() + 2 * 86400 + 600}
        w.dealspage.free_res = {'items': [item], 'fetched_at': None, 'stale': False,
                                'error': None}
        w.dealspage._free_loaded = True
        d, _ = self._discover(w, news=[], deals={}, gamedb_enabled=False)
        card = d.cards[0]
        with mock.patch.object(w.theatre_sheet, 'choose') as ch:
            card.activated.emit(card)                                 # A
        title, rows = ch.call_args[0][0], ch.call_args[0][1]
        self.assertEqual(title, "Free Quest")
        self.assertEqual([r[0] for r in rows], ["Claim on Epic · leaves Theatre"])
        self.assertEqual(ch.call_args[1]['sub'], "ends in 2d")
        opened = []
        with mock.patch.object(w.dealspage, '_open', opened.append):
            rows[0][2]()
        self.assertEqual(opened, ['https://www.gamerpower.com/open/7'])
        w.dealspage.free_res = {}
        w.set_theatre(False)

    def test_theatre_library_sort_filter_and_group(self):
        w = self.win
        w.activateWindow()
        w.set_theatre(True)
        th = w.theatre
        sheet = w.theatre_sheet
        games = fake_games() + [
            {'slug': 'delta', 'display_name': 'Delta', 'source': 'steam', 'appid': 4,
             'launcher': 'steam://rungameid/4', 'playtime_minutes': 500,
             'last_played': '2026-10-01T10:00:00', 'collections': ['Couch', 'Co-op'],
             'added_at': '2026-10-02T10:00:00'},
            {'slug': 'eps', 'display_name': 'Epsilon', 'source': 'nexus', 'launcher': None,
             'collections': ['Couch']}]
        for g in games:
            g.setdefault('installed', True)

        def order():
            flows = [th.lib_flow] + [g.flow for g in th._lib_groups]    # layout order
            return [flow.itemAt(i).widget().game['slug'] for flow in flows
                    for i in range(flow.count())]
        with mock.patch.object(w.prefs, 'save'), \
                mock.patch('nexus.gui.theatre.is_installed', lambda g: g['slug'] != 'eps'), \
                mock.patch('nexus.gui.theatre.COLLECTION_NAMES', ['Couch', 'Co-op']):
            th.set_games(games)
            # All games: the grid (w-100; Browse, the rows, is the default).
            th.set_library_state({'sort': 'name', 'show': 'installed', 'view': 'all'})
            QApplication.processEvents()
            self.assertEqual(order(), ['alpha', 'steam-1', 'delta', 'gamma'])
            self.assertEqual(th.lib_chip.text(), "A to Z  ·  Installed  ·  4 games")
            w._pad_action('view') if th.tabs.current() == 'library' else None
            th.tabs.set_current('library', emit=True)
            w._open_library_sheet()
            self.assertTrue(sheet.isVisible())
            rows = [b.text() for b in sheet.findChildren(QPushButton) if b.isVisible()]
            self.assertEqual(rows[:5], ["A to Z", "Recently played", "Most played",
                                        "Recently added", "By collection"])
            saved = []
            th.library_changed.connect(saved.append)
            next(b for b in sheet.findChildren(QPushButton) if b.text() == "Most played").click()
            QApplication.processEvents()
            self.assertTrue(sheet.isVisible())                  # stays up
            self.assertEqual(order(), ['delta', 'alpha', 'steam-1', 'gamma'])
            self.assertEqual(saved[-1], {'sort': 'most', 'show': 'installed', 'view': 'all'})
            self.assertEqual(th.lib_chip.text(), "Most played  ·  Installed  ·  4 games")
            next(b for b in sheet.findChildren(QPushButton) if b.text() == "Everything").click()
            QApplication.processEvents()
            self.assertEqual(len(order()), 5)
            next(b for b in sheet.findChildren(QPushButton) if b.text() == "By collection").click()
            QApplication.processEvents()
            self.assertEqual(order().count('delta'), 2)         # under both collections
            heads = [lab.text() for lab in th.lib_page.findChildren(QLabel)
                     if lab.objectName() == "TheatreLabel"]
            self.assertEqual(heads, ["COUCH", "CO-OP", "NO COLLECTION"])
            sheet.close_sheet()
        w.set_theatre(False)

    def test_spotlight_pins_the_running_game(self):
        w = self.win
        w.activateWindow()
        w.set_theatre(True)
        th, hero = w.theatre, w.theatre.hero
        g = w._games[1]
        other = next(x for x in w._games if x['slug'] != g['slug'] and x.get('installed', True))
        with mock.patch.object(w, 'run', lambda *a, **k: None):
            self._play(w, g)
            g = w.game(g['slug'])
            g['session_base'] = 600                         # 10 h before this session
            w._home_sig = None
            w.apply_filter()
            QApplication.processEvents()
            self.assertTrue(hero.is_pinned())
            self.assertEqual(hero.game['slug'], g['slug'])
            self.assertIn("NOW PLAYING", hero.kicker.text())
            self.assertIn("42 MIN", hero.kicker.text())
            self.assertEqual(hero.btn.text(), "Resume")
            self.assertTrue(hero.btn.isEnabled())
            self.assertEqual(hero.btn_details.text(), "Quit game")
            t0 = w._session_start[g['slug']]
            self.assertIn(f"Started at {t0:%H:%M}", hero.fact.text())
            self.assertIn(f"{max(g.get('playtime_minutes') or 0, 642) / 60:.1f} h played",
                          hero.fact.text())
            hero.show_game(other)                           # pinned: focus doesn't move it
            self.assertEqual(hero.game['slug'], g['slug'])
            tile = next(t for t in th.findChildren(nx.GameTile) if t.game['slug'] == g['slug'])
            self.assertEqual(tile.caption_sub(), "Playing · 42 min")
            hero.btn.setFocus()
            w._update_hints()
            self.assertIn(('a', 'Resume'), w.hints._shown[1])
            with mock.patch.object(w, 'resume_game') as resume:
                hero.btn.click()
            self.assertEqual(resume.call_args[0][0]['slug'], g['slug'])
            hero.btn_details.click()                        # Quit game: asks in the modal
            self.assertTrue(w.theatre_modal.isVisible())
            self.assertEqual(QApplication.focusWidget().text(), "Cancel")
            self.assertEqual(w.theatre_modal.title.text(), f"Quit {g['display_name']}?")
            w._escape()
            self.assertFalse(w.theatre_modal.isVisible())
            w._apply_running(set())                         # closed: the pin lets go
            # A 42 min session opens its band once the game closes, which
            # disables the stage; the test_session_band_* tests cover that.
            w._session_pending = None
            w._launching[g['slug']] = time.monotonic()      # starting again
            w._mark_states()
            w._home_sig = None
            w.apply_filter()
            QApplication.processEvents()
            self.assertTrue(hero.is_pinned())
            self.assertIn("STARTING", hero.kicker.text())
            self.assertEqual(hero.btn.text(), "Starting…")
            self.assertFalse(hero.btn.isEnabled())          # nothing to go back to yet
            self.assertTrue(hero.btn_details.isHidden())
            w._launching.clear()
            w._mark_states()
            w._home_sig = None
            w.apply_filter()
            QApplication.processEvents()
            self.assertFalse(hero.is_pinned())
            self.assertEqual(hero.btn_details.text(), "Details")
            self.assertTrue(hero.btn.isEnabled())
        w.set_theatre(False)

    def test_resume_focuses_the_remembered_window_off_the_gui_thread(self):
        import threading
        from PyQt6.QtCore import QThreadPool
        w = self.win
        g = dict(w._games[1], playing=True)
        focused, on_gui = [], []
        wins = [[{'id': 1, 'app_id': 'nexus', 'pid': os.getpid()},
                 {'id': 9, 'app_id': f"steam_app_{g['appid']}"},
                 {'id': 5, 'app_id': 'org.kde.konsole', 'title': 'shell'}]]

        def windows():
            on_gui.append(threading.current_thread() is threading.main_thread())
            return wins[0]

        def settle():
            for _ in range(2):
                QThreadPool.globalInstance().waitForDone(2000)
                QApplication.processEvents()
        with mock.patch.object(winfocus, 'available', lambda: True), \
                mock.patch.object(winfocus, 'windows', windows), \
                mock.patch.object(winfocus, 'focus', lambda i: focused.append(i) or True), \
                mock.patch.object(w, 'showMinimized') as minimise:
            w._game_window[g['slug']] = 9                   # the hand-off found it
            w.resume_game(g)
            settle()
            self.assertEqual(focused, [9])
            self.assertEqual(w._return_to.get(g['slug']), 1)   # and back here at the end
            wins[0] = [wins[0][0], {'id': 12, 'app_id': f"steam_app_{g['appid']}"},
                       wins[0][2]]                          # a new window: picked again
            w.resume_game(g)
            settle()
            self.assertEqual(focused, [9, 12])
            self.assertEqual(w._game_window[g['slug']], 12)
            wins[0] = [wins[0][0], wins[0][2]]              # only a terminal: not it
            w.resume_game(g)
            settle()
            self.assertEqual(focused, [9, 12])
            minimise.assert_called_once_with()              # step aside instead
        self.assertTrue(on_gui)
        self.assertNotIn(True, on_gui)
        with mock.patch.object(winfocus, 'available', lambda: False), \
                mock.patch.object(w, 'showMinimized') as minimise:
            w.resume_game(g)                                # no compositor help
            minimise.assert_called_once_with()
        w._game_stopped(g['slug'])
        self.assertNotIn(g['slug'], w._game_window)

    def test_stop_job_polls_at_once(self):
        w = self.win
        job = nx.Job([*nx.CLI, '--stop', 'steam-1'], "Quitting Beta", 'steam-1', 'tool')
        job.state = 'done'
        with mock.patch.object(w, '_poll_running') as poll:
            w._job_done(job)
            QApplication.processEvents()
        poll.assert_called_once_with()

    def test_session_minutes_and_played(self):
        now = datetime(2026, 10, 30, 21, 44)
        g = {'playing': True, 'session_start': now - timedelta(minutes=42, seconds=50),
             'playtime_minutes': 8460, 'session_base': 8460}
        self.assertEqual(nx.session_minutes(g, now), 42)
        self.assertEqual(nx.played_minutes(g, now), 8502)
        g['playtime_minutes'] = 9000                        # a reload caught up: the larger
        self.assertEqual(nx.played_minutes(g, now), 9000)
        self.assertIsNone(nx.session_minutes(dict(g, playing=False), now))
        self.assertEqual(nx.played_minutes(dict(g, playing=False), now), 9000)
        a = {'slug': 'a', 'playing': True, 'session_start': now - timedelta(hours=1)}
        b = {'slug': 'b', 'playing': True, 'session_start': now}
        c = {'slug': 'c', 'launching': True}
        self.assertIs(nx.now_playing([a, b, c]), b)        # started last
        self.assertIs(nx.now_playing([c, {'slug': 'd'}]), c)
        self.assertIsNone(nx.now_playing([{'slug': 'd'}]))

    def test_theatre_drawer_sections_and_reader(self):
        w = self.win
        w.set_theatre(True)
        g = w._games[1]                                       # Steam, appid 1
        w.theatre.open_game(g)
        d = w.theatre.details
        dr = d.drawer
        # The stage: no pills, no Back button, no row of cards; tabs only.
        self.assertFalse(hasattr(d, 'cards'))
        self.assertFalse([b for b in d.findChildren(QPushButton) if b.text() == "Back"])
        self.assertFalse(d.expanded())
        self.assertFalse(dr.pages.isVisibleTo(d))
        self.assertEqual(dr.visible_keys(), ['overview'])      # nothing else known yet
        d.set_info(tips={'protondb': {'tier': 'gold', 'total': 9},
                         'gamedb': {'list': 'library', 'hltb': {'main': 10}}},
                   news=[{'appid': 1, 'title': 'Patch', 'summary': 'Fixes',
                          'date': '2026-10-01T10:00:00'},
                         {'appid': 2, 'title': 'Other game'}],
                   store={'store': {'blurb': 'A game about tests.', 'developers': ['Dev'],
                                    'trailers': [{'name': 'Launch trailer',
                                                  'url': 'https://example.invalid/t.m3u8'}]}})
        # Compatibility is a Proton fact: no section without Proton.
        self.assertEqual('compat' in dr.visible_keys(), features.has('proton'))
        self.assertIn('news', dr.visible_keys())
        self.assertIn('media', dr.visible_keys())
        self.assertNotIn('achievements', dr.visible_keys())   # this game has none
        self.assertEqual(dr.about.text(), 'A game about tests.')
        if features.has('proton'):                            # the tier, as its badge (w-135)
            from nexus.gui.overview import TierBadge
            badges = dr.sections['compat'].findChildren(TierBadge)
            self.assertEqual([b.accessibleName() for b in badges], ["ProtonDB Gold"])
        # D-pad Down from Play reaches the tabs and opens the drawer.
        w.activateWindow()
        d.btn_play.setFocus()
        self._key(d.btn_play, Qt.Key.Key_Down)
        self.assertTrue(d.expanded())
        self.assertTrue(dr.isAncestorOf(QApplication.focusWidget()))
        self.assertTrue(d.band_play.isVisible())              # Play, one Up away
        self.assertFalse(d.btn_play.isVisible())
        # News: one row for this game only; A opens it in the reader.
        dr.show_section('news')
        rows = dr.sections['news'].findChildren(nx.TheatreRow)
        self.assertEqual([r.title for r in rows], ['Patch'])
        rows[0].setFocus()
        self._key(rows[0], Qt.Key.Key_Return)
        self.assertTrue(dr.reader_open())
        self.assertIn('Fixes', dr.reader.toPlainText())
        w._escape()                                           # B: the reader...
        self.assertTrue(d.expanded())
        self.assertFalse(dr.reader_open())
        self.assertIs(QApplication.focusWidget(), rows[0])
        w._escape()                                           # ...the drawer...
        self.assertFalse(d.expanded())
        self.assertTrue(d.isVisible())
        self.assertIs(QApplication.focusWidget(), d.btn_play)
        w._escape()                                           # ...then the page
        self.assertFalse(d.isVisible())
        self.assertTrue(w._theatre)
        w.set_theatre(False)

    OV_TIPS = {'protondb': {'tier': 'gold', 'total': 9, 'url': 'https://www.protondb.com/app/1'},
               'deck': {'deck': 'Verified'},
               'hltb': {'main': 12, 'plus': 18, 'source': 'hltb'},
               'pcgw': {'support': {'4K': 'true', 'Ultrawide': 'hackable'}}}
    OV_STORE = {'store': {'blurb': 'A game about tests.', 'developers': ['Dev'],
                          'release': '3 Mar, 2021', 'url': 'https://store.steampowered.com/app/1/'},
                'reviews': {'desc': 'Very Positive', 'percent': 91, 'total': 5000}}

    def test_theatre_overview_same_sections_as_desktop(self):
        """w-135: the drawer's Overview and the desktop's are built from the
        same facts and the same model: same tiles in the same order, bar the
        links (a TV never opens a browser)."""
        w = self.win
        w.set_theatre(True)
        g = w._games[1]
        w.theatre.open_game(g)
        d = w.theatre.details
        d.set_info(tips=self.OV_TIPS, store=self.OV_STORE)
        QApplication.processEvents()
        with patch_gui('cli_json', lambda *a, **k: None):
            panel = nx.DetailsPanel()
            panel.show_games([g])
            panel._fill_about(self.OV_STORE)
            panel._fill_tips(self.OV_TIPS)
        try:
            desk = [k for k in panel.tiles.keys() if k not in ('links', 'studio')]   # no browser, no Library pages on a TV
            self.assertIn('players', desk)
            self.assertIn('length', desk)
            self.assertEqual(d.drawer.tiles.keys(), desk)
            self.assertEqual(d.drawer.tiles.tile['length'].cells[0][0].text(),
                             panel.tiles.tile['length'].cells[0][0].text())
            self.assertEqual(d.drawer.credits.text(), "Dev · 2021")
            self.assertEqual(d.drawer.about.text(), 'A game about tests.')
            self.assertNotIn('links', d.drawer.tiles.tile)
            self.assertNotIn('studio', d.drawer.tiles.tile)
            # The progress line takes the main story from the same record.
            self.assertIn("12 h", d.drawer.progress_sub.text())
        finally:
            panel.deleteLater()
        w.set_theatre(False)

    def test_theatre_overview_tiles_pad_focus(self):
        """w-135: Down from the Overview tab reaches the first tile, Right the
        next (scrolling it into view), Up goes back to the tab; A on a tile
        is not an action."""
        from nexus.gui.input import focus_and_reveal
        w = self.win
        w.set_theatre(True)
        w.theatre.open_game(w._games[1])
        d = w.theatre.details
        d.set_info(tips=self.OV_TIPS, store=self.OV_STORE)
        w.activateWindow()
        d.expand()
        QApplication.processEvents()
        dr = d.drawer
        tiles = [dr.tiles.tile[k] for k in dr.tiles.keys()]
        self.assertGreaterEqual(len(tiles), 3)
        tab = dr.tabs.item('overview')
        tab.setFocus()
        QApplication.processEvents()
        if QApplication.focusWidget() is not tab:
            self.skipTest("offscreen gave no focus")
        nxt = w.spatial.move(tab, Qt.Key.Key_Down)
        self.assertIs(nxt, tiles[0])
        focus_and_reveal(nxt)
        QApplication.processEvents()
        self.assertIs(QApplication.focusWidget(), tiles[0])
        self.assertEqual([k for k, _t in d.hints(tiles[0]) if k == 'a'], [])
        nxt = w.spatial.move(tiles[0], Qt.Key.Key_Right)
        self.assertIs(nxt, tiles[1])
        focus_and_reveal(nxt)
        QApplication.processEvents()
        self.assertIs(QApplication.focusWidget(), tiles[1])
        last = tiles[-1]
        focus_and_reveal(last)
        QApplication.processEvents()
        view = dr.tiles_scroll.viewport().rect()
        self.assertTrue(view.contains(last.mapTo(dr.tiles_scroll.viewport(),
                                                 last.rect().center())))      # scrolled into view
        self.assertIs(w.spatial.move(tiles[0], Qt.Key.Key_Up), tab)
        w.set_theatre(False)

    def test_theatre_achievements_section(self):
        w = self.win
        w.set_theatre(True)
        g = dict(w._games[1], achievements=[3, 4])
        asked = []
        with patch_gui('cli_json', lambda args, cb, *a, **k: asked.append((args, cb))):
            w.theatre.open_game(g)
        d = w.theatre.details
        self.assertIn('achievements', d.drawer.visible_keys())
        self.assertEqual(d.drawer.ach_line.text(), "3 of 4 achievements")    # Overview too
        cb = next(cb for args, cb in asked if args[0] == '--achievements')
        cb({'items': [{'title': 'First', 'unlocked': True}]}, '')
        row = d.drawer.sections['achievements'].findChild(nx.TheatreRow)
        self.assertIn('First', row.more)
        # A fresh memo answers inside the fill: still one list, not two.
        g2 = dict(g, slug='steam-9', appid=9)
        with patch_gui('cli_json', lambda args, cb, *a, **k: cb(
                {'items': [{'title': 'Now', 'unlocked': True}]}, '')):
            w.theatre.open_game(g2)
        QApplication.processEvents()
        rows = d.drawer.sections['achievements'].findChildren(nx.TheatreRow)
        self.assertEqual([r.title for r in rows if not r.isHidden()], ["Every achievement"])
        w.set_theatre(False)

    def test_theatre_media_plays_trailers_in_theatre(self):
        w = self.win
        w.set_theatre(True)
        w.theatre.open_game(w._games[1])
        d = w.theatre.details
        trailer = {'name': 'Launch trailer', 'url': 'https://example.invalid/t.m3u8'}
        d.set_info(store={'store': {'trailers': [trailer]}})
        d.cycle_section(1)                                    # RB opens the drawer...
        d.cycle_section(1)                                    # ...and moves along
        self.assertEqual(d.drawer.tabs.current(), 'media')
        shot = d.drawer.sections['media'].findChild(nx.TheatreShot)
        self.assertEqual(d.drawer.media_title.text(), 'Launch trailer')
        played = []
        with mock.patch.object(w.theatre.trailer, 'play', lambda t, name='': played.append(t)):
            shot.setFocus()
            self._key(shot, Qt.Key.Key_Return)
        self.assertEqual(played, [trailer])
        w.set_theatre(False)

    def test_theatre_b_order(self):
        """B: the trailer, the reader, the drawer, the page (back to the
        search it came from), the search, then Home; never out of Theatre."""
        w = self.win
        w.set_theatre(True)
        w.activateWindow()
        th = w.theatre
        w._pad_action('page-next')                            # Library
        th.open_game(w._games[1])
        d = th.details
        d.set_info(news=[{'appid': 1, 'title': 'Patch', 'summary': 'Fixes'}])
        d.cycle_section(1)
        d.drawer.show_section('news')
        d._open_row(d.drawer.sections['news'].findChild(nx.TheatreRow))
        th.trailer.show()                                     # as if a trailer played
        th.trailer.raise_()
        self.assertIs(w.nav_scope(), th.trailer)
        steps = []
        for _ in range(5):
            w._escape()
            steps.append((th.trailer.isVisible(), d.drawer.reader_open(), d.expanded(),
                          d.isVisible(), th.tabs.current()))
        self.assertEqual(steps, [(False, True, True, True, 'library'),
                                 (False, False, True, True, 'library'),
                                 (False, False, False, True, 'library'),
                                 (False, False, False, False, 'library'),
                                 (False, False, False, False, 'home')])
        w._pad_action('search')                               # from the search...
        th.search.picked.emit(w._games[0])
        d.cycle_section(1)
        w._escape()                                           # ...the drawer, then the search
        self.assertTrue(d.isVisible())
        w._escape()
        self.assertTrue(th.search.isVisible())
        w._escape()
        self.assertFalse(th.search.isVisible())
        w._escape()
        self.assertTrue(w._theatre)
        w.set_theatre(False)

    def test_theatre_lb_rb_switch_sections_on_the_game_page(self):
        w = self.win
        w.set_theatre(True)
        th = w.theatre
        w._pad_action('page-next')                            # elsewhere: the tabs
        self.assertEqual(th.tabs.current(), 'library')
        th.open_game(w._games[1])
        d = th.details
        d.set_info(news=[{'appid': 1, 'title': 'Patch'}],
                   store={'store': {'trailers': [{'url': 'https://example.invalid/t'}]}})
        w._pad_action('page-next')                            # opens the drawer
        self.assertTrue(d.expanded())
        self.assertEqual(d.drawer.tabs.current(), 'overview')
        w._pad_action('page-next')
        self.assertEqual(d.drawer.tabs.current(), 'media')
        w._pad_action('page-prev')
        w._pad_action('page-prev')                            # wraps, skipping hidden ones
        self.assertEqual(d.drawer.tabs.current(), d.drawer.visible_keys()[-1])
        self.assertEqual(th.tabs.current(), 'library')        # the tabs behind stay put
        th.close_game()
        w._pad_action('page-prev')                            # off the page: tabs again
        self.assertEqual(th.tabs.current(), 'home')
        w.set_theatre(False)

    def test_theatre_spotlight_follows_jump_back_in(self):
        w = self.win
        w.set_theatre(True)
        w.activateWindow()
        QApplication.processEvents()
        th = w.theatre
        spot = th.hero
        self.assertIsInstance(spot, nx.TheatreSpotlight)
        self.assertFalse(spot.timer.isActive())                # no rotation
        for x in (spot.btn_prev, spot.btn_next, spot.dots, spot.btn_more):
            self.assertTrue(x.isHidden())
        self.assertEqual(spot.game['slug'], 'alpha')            # the last played
        self.assertIn("2.0 h played", spot.fact.text())         # one line, no pills
        row = th.home.findChildren(nx.ShelfRow)[0]               # Home's (not the Library's)
        self.assertEqual(row.title, "Jump back in")
        tile = row.tiles[1]
        tile.setFocus()
        QApplication.processEvents()
        self.assertEqual(spot.game['slug'], tile.game['slug'])  # follows focus
        th.home.findChildren(nx.ShelfRow)[1].tiles[0].setFocus()   # another shelf: stays
        QApplication.processEvents()
        self.assertEqual(spot.game['slug'], tile.game['slug'])
        spot.btn.setFocus()
        self._key(spot.btn, Qt.Key.Key_Menu)                    # X: the sheet
        self.assertTrue(w.theatre_sheet.isVisible())
        w._escape()
        spot.btn_details.click()                                # Details: the game page
        self.assertTrue(th.details.isVisible())
        self.assertEqual(th.details.game['slug'], tile.game['slug'])
        w._escape()
        w.set_theatre(False)

    def test_theatre_favourite_label_follows_the_state(self):
        w = self.win
        w.set_theatre(True)
        g = w._games[0]
        w.theatre.open_game(g)
        d = w.theatre.details
        d.btn_fav.click()
        QApplication.processEvents()
        self.assertEqual(d.btn_fav.text(), nx.G['star'])
        self.assertEqual(d.btn_fav.toolTip(), "Favourite")
        d.btn_fav.click()
        QApplication.processEvents()
        self.assertEqual(d.btn_fav.text(), nx.G['star_outline'])
        self.assertEqual(d.btn_fav.toolTip(), "Add to favourites")
        w.set_theatre(False)

    def test_theatre_default_focus_skips_a_disabled_play(self):
        w = self.win
        w.set_theatre(True)
        g = dict(w._games[0], launching=True)                 # Starting…
        w.theatre.open_game(g)
        d = w.theatre.details
        self.assertFalse(d.btn_play.isEnabled())
        self.assertFalse(d.band_play.isEnabled())             # the band's Play too
        self.assertIs(w.theatre.default_focus(), d.btn_fav)
        w._game_changed(g['slug'])                            # the real game: both follow
        self.assertTrue(d.btn_play.isEnabled())
        self.assertTrue(d.band_play.isEnabled())
        self.assertEqual(d.btn_play.text(), "Play")
        w.set_theatre(False)

    def test_theatre_game_page_resumes_a_running_game(self):
        w = self.win
        w.set_theatre(True)
        g = dict(w._games[0], playing=True, session_start=datetime.now())
        w.theatre.open_game(g)
        d = w.theatre.details
        self.assertEqual((d.btn_play.text(), d.band_play.text()), ("Resume", "Resume"))
        self.assertTrue(d.btn_play.isEnabled())
        self.assertIn("NOW PLAYING", d.kicker.text())
        self.assertEqual(d.hints(d.btn_play)[0], ('a', "Resume"))
        acts = []
        with mock.patch.object(w, 'resume_game', acts.append), \
                mock.patch.object(w, 'on_game_action', lambda *a: acts.append(a)):
            d.btn_play.click()
        self.assertEqual([a['slug'] for a in acts], [g['slug']])   # Resume, never a launch
        keys = [a.key for a in nx.game_actions(g, theatre=True)]
        self.assertIn('quit-game', keys)                     # Quit game under Options
        self.assertNotIn('quit-game', [a.key for a in nx.game_actions(g)])
        self.assertNotIn('quit-game', [a.key for a in nx.game_actions(w._games[0],
                                                                      theatre=True)])
        w.set_theatre(False)

    def test_pad_on_desktop_gets_the_sheet_and_hints(self):
        w = self.win
        saved = dict(w.ctrl.pads.pads)
        w.ctrl.pads.pads[99] = (None, 'Test pad', 'ps')
        try:
            w.input.set('mouse')
            self.assertFalse(w.hints.isVisible())
            w.input.set('pad')
            self.assertTrue(w.hints.isVisible())
            w._show_menu(w._games[0], QPoint())
            self.assertTrue(w.sheet.isVisible())
            self.assertIsNone(QApplication.activePopupWidget())
            w._escape()
            self.assertFalse(w.sheet.isVisible())
            w.input.set('mouse')
            self.assertFalse(w.hints.isVisible())
        finally:
            w.ctrl.pads.pads.clear()
            w.ctrl.pads.pads.update(saved)

    def test_input_mode_from_events(self):
        from PyQt6.QtCore import QEvent, QPointF
        from PyQt6.QtGui import QMouseEvent
        w = self.win
        w.input.set('pad')
        self._key(w.search, Qt.Key.Key_Down)          # posted-style (not spontaneous)
        self.assertEqual(w.input.mode, 'pad')              # …keys we send keep 'pad'
        w.input.set('mouse')
        self._key(w.search, Qt.Key.Key_Tab)
        self.assertEqual(w.input.mode, 'keyboard')
        QApplication.sendEvent(w, QMouseEvent(
            QEvent.Type.MouseButtonPress, QPointF(3, 3), QPointF(3, 3),
            Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier))
        self.assertEqual(w.input.mode, 'mouse')

    def test_owned_games_install_through_the_store(self):
        from unittest import mock
        w = self.win
        owned = {'slug': 'steam-30', 'display_name': 'Thirty', 'source': 'steam', 'appid': 30,
                 'installed': False, 'install_url': 'steam://install/30',
                 'launcher': 'steam://rungameid/30', 'playtime_minutes': 90}
        w._on_library({'games': fake_games() + [owned], 'disks': []}, '')
        QApplication.processEvents()
        g = next(x for x in w._games if x['slug'] == 'steam-30')
        self.assertNotIn('steam-30', w.homeview.tiles)          # Home: installed games only
        self.assertNotIn(g, nx.featured_games(nx._visible_games(w)))
        w.go(w.LIBRARY)
        w._set_owned_view('installed')
        self.assertNotIn('steam-30', w.views.currentWidget().tiles)
        w._set_owned_view('all')
        self.assertIs(w.views.currentWidget(), w.library)        # a grid, not shelves
        self.assertIn('steam-30', w.library.tiles)
        self.assertEqual(nx.play_label(g), "Install")
        keys = [a.key for a in nx.game_actions(g)]
        self.assertNotIn('open-folder', keys)
        self.assertNotIn('steam-verify', keys)
        runs = []
        with mock.patch.object(w, 'run', lambda *a, **k: runs.append(a[0])), \
                patch_gui('cli_json', lambda *a, **k: None):
            w.on_game_action('launch', g)
        self.assertEqual(runs, [['--open-url', 'steam://install/30']])
        self.assertEqual(nx.play_label(g), "Waiting for Steam")
        self.assertFalse(nx.play_enabled(g))                     # no second dialog
        self.assertTrue(w._install_timer.isActive())
        # Steam starts downloading, then finishes: progress, then a toast + Play.
        toasts = []
        done = dict(owned, installed=True)
        done.pop('installing', None)
        # The poll reads Steam's manifests (steamlib.downloads); a download
        # starting or finishing reloads the library once, progress doesn't.
        progress = {'done': 25, 'total': 100, 'paused': False}
        polls = ({'steam': {30: progress}, 'steam_installed': [], 'heroic': []},
                 {'steam': {30: dict(progress, done=60)}, 'steam_installed': [], 'heroic': []},
                 {'steam': {}, 'steam_installed': [30], 'heroic': []})
        libraries = (fake_games() + [dict(owned, installing=progress)], None,
                     fake_games() + [done])
        reloads = []
        for poll, games in zip(polls, libraries):
            data = {'games': games, 'disks': []}
            with patch_gui('in_thread', lambda fn, cb, d=poll: cb(d, None)), \
                    patch_gui('cli_json', lambda a, cb, *_x, d=data, **_k:
                                      (reloads.append(a), cb(d, ''))), \
                    mock.patch.object(w, 'toast', lambda *a, **k: toasts.append(a[0])):
                w._install_tick()
            cur = next(x for x in w._games if x['slug'] == 'steam-30')
            if games and not nx.is_installed(cur):
                self.assertEqual(nx.play_label(cur), "Installing 25%")
            elif not games:
                self.assertEqual(nx.play_label(cur), "Installing 60%")   # in place
        self.assertEqual(len([a for a in reloads if a[0] == '--library']), 2)
        self.assertTrue(nx.is_installed(cur))
        self.assertTrue(any('installed' in t for t in toasts), toasts)
        self.assertFalse(w._install_timer.isActive())
        w._set_owned_view('installed')

    def test_theatre_ready_to_install_row(self):
        w = self.win
        owned = {'slug': 'heroic-gog-x', 'display_name': 'Ex', 'source': 'heroic',
                 'installed': False, 'install_url': 'heroic://launch/gog/x'}
        w._on_library({'games': fake_games() + [owned], 'disks': []}, '')
        w.set_theatre(True)
        QApplication.processEvents()
        titles = [r.findChild(QLabel).text() for r in w.theatre.findChildren(nx.ShelfRow)]
        self.assertTrue(any('Ready to install' in t for t in titles), titles)
        self.assertNotIn(owned['slug'], [g['slug'] for g in w.theatre.hero.games])
        w.set_theatre(False)

    def test_theatre_search_with_the_on_screen_keyboard(self):
        w = self.win
        owned = {'slug': 'steam-30', 'display_name': 'Gamma Quest™', 'source': 'steam',
                 'installed': False, 'install_url': 'steam://install/30'}
        w._on_library({'games': fake_games() + [owned], 'disks': []}, '')
        w.set_theatre(True)
        w._pad_action('search')                                 # Y
        srch = w.theatre.search
        self.assertTrue(srch.isVisible())
        self.assertIs(w.nav_scope(), srch)
        for ch in 'gam':
            srch.keys[ch].click()                               # A on keys
        found = [srch.flow.itemAt(i).widget().game['slug'] for i in range(srch.flow.count())]
        self.assertEqual(found, ['gamma', 'steam-30'])         # installed first, owned too
        srch.keys['q'].setFocus()
        self._key(srch.keys['q'], Qt.Key.Key_Menu)          # X: delete
        self.assertEqual(srch.query, 'ga')
        w._pad_action('search')                                 # Y: a space
        self.assertEqual(srch.query, 'ga ')
        srch.picked.emit(w._games[2])                           # A on a result
        self.assertFalse(srch.isVisible())
        self.assertTrue(w.theatre.details.isVisible())
        w._escape()                                             # B: back to the search
        self.assertTrue(srch.isVisible())
        self.assertEqual(srch.query, 'ga ')
        w._escape()                                             # B: close it
        self.assertFalse(srch.isVisible())
        self.assertTrue(w.theatre.pages.isEnabled())
        self.assertTrue(w._theatre)
        w.set_theatre(False)

    def test_badges(self):
        self.win._deals_count(7)
        self.assertEqual(self.win.tabs._badges[self.win.DEALS].text(), '7')
        self.win._health_counts(2, 1)
        icon = self.win.icons[self.win.SYSTEM]
        self.assertEqual(icon.badge(), '2')
        self.win.jobs.active = lambda: [object()]          # a running job wins
        try:
            self.win._jobs_changed()
            self.assertEqual(icon.badge(), '1')
        finally:
            del self.win.jobs.active

    def test_system_aliases(self):
        w = self.win
        for alias, (page, section) in w.PAGE_ALIASES.items():
            w.go(alias)
            self.assertEqual(w.current(), page)
            self.assertEqual(w.pages[page].section(), section)
            self.assertTrue(w._showing(alias))
        w.go(w.STORAGE)
        self.assertTrue(w.icons[w.SYSTEM].isChecked())
        self.assertFalse(w._showing(w.HEALTH))
        self.assertNotIn('activity', w.pages)               # sections, not pages

    def test_system_disk_ring(self):
        disk = {'path': '/mnt/games', 'used': 90, 'total': 100, 'free': 10}
        self.win._on_library({'games': fake_games(), 'disk': disk, 'disks': [disk]}, '')
        self.assertAlmostEqual(self.win.icons[self.win.SYSTEM].usage, 0.9)

    def _system(self, size='wide', checks='ok', disks=None, jobs=(), ge=None, crash=None):
        """The System card at `size`, after the window knows these facts."""
        w = self.win
        w.prefs.dashboard = [dict(i, size=size) if i['id'] == 'system' else i
                             for i in nx.dash_kind_defaults()]
        w.dashboard.relayout(force=True)
        w.health.checks = ([{'status': 'pass', 'title': f'c{i}'} for i in range(6)]
                           if checks == 'ok' else checks)
        w._disks = disks if disks is not None else [
            {'path': '/home', 'used': 588, 'total': 1000, 'free': 412 * 10 ** 9}]
        w.protonpage.info = ge if ge is not None else {
            'default': 'GE-Proton10-25', 'families': {'ge': {'update': False}}}
        w._native_crash = crash
        w.jobs.jobs[:] = list(jobs)
        self.addCleanup(w.jobs.jobs.clear)
        w.dashboard.refresh(['system'])
        QApplication.processEvents()
        return w.dashboard.widgets['system']

    @linux_features
    def test_system_is_one_quiet_line_when_all_is_fine(self):
        """w-165: nothing needs you -> one line, no title row, no tiles; the line
        is the one focus stop and opens System."""
        w = self.win
        sysw = self._system('small')
        self.assertEqual(sysw.tiles, [])
        self.assertEqual(sysw.line.main, "All good \u00b7 412.0 GB free")
        self.assertEqual(sysw.line.more, "")                  # Small: just the one line
        self.assertFalse(sysw.title_label.isVisibleTo(sysw))
        self.assertIs(sysw.first_stop, sysw.quiet_row)
        self.assertTrue(sysw.quiet_row.focusPolicy() & Qt.FocusPolicy.StrongFocus)
        sysw.quiet_row.clicked.emit()
        self.assertEqual(w.current(), w.SYSTEM)
        wide = self._system('wide')
        self.assertEqual(wide.line.main, "All good \u00b7 412.0 GB free")
        self.assertEqual(wide.line.more, "GE-Proton10-25 \u00b7 6 checks passed")
        self.assertLess(wide.sizeHint().height(), 80)               # a line, not ~170 px of tiles

    @linux_features
    def test_system_quiet_line_checking_and_notes(self):
        sysw = self._system('small', checks=[])
        self.assertEqual(sysw.line.main, "Checking your setup\u2026")
        self.assertEqual(sysw.tiles, [])
        sysw = self._system('small', checks=[{'status': 'pass', 'title': 'a'},
                                             {'status': 'warn', 'title': 'b'}])
        self.assertEqual(sysw.line.main, "All good \u00b7 1 note \u00b7 412.0 GB free")
        self.assertEqual(sysw.line.color, nx.P['warning'])
        self.assertEqual(sysw.tiles, [])

    @linux_features
    def test_system_tiles_come_back_with_the_one_thing_on_top(self):
        w = self.win
        sysw = self._system('small', checks=[{'status': 'fail', 'title': 'Vulkan driver missing',
                                              'fix': 'Install vulkan-radeon'}])
        self.assertEqual([t.key for t in sysw.tiles], ['activity', 'storage', 'health', 'proton'])
        self.assertTrue(sysw.title_label.isVisibleTo(sysw))
        self.assertEqual(sysw.action.text(), "Open Health")
        self.assertLess(sysw.action.mapTo(sysw, QPoint(0, 0)).y(),
                        sysw.tiles[0].mapTo(sysw, QPoint(0, 0)).y())      # above the tiles
        self.assertIs(sysw.first_stop, sysw.action)
        self.assertEqual(sysw.open_btn.focusPolicy(), Qt.FocusPolicy.NoFocus)
        # no coloured side border: the colour is on the text and icon (rule, w-165)
        for x in [sysw] + sysw.findChildren(QWidget):
            self.assertNotIn('border-left', x.styleSheet())
        sysw.action.click()
        self.assertEqual((w.current(), w.system.section()), (w.SYSTEM, 'health'))
        # the same at Wide, and the tiles stay when it is a running job
        wide = self._system('wide', jobs=[SimpleNamespace(
            title="Installing Hades II", state='running', step="Copying", progress=(42, 100),
            active=True, kind='install', name="Hades II", detail='', ended=None, argv=['x'],
            log=[], slug='hades', proc=None)])
        self.assertEqual((wide.action.text(), len(wide.tiles)), ("Show", 4))
        shown = []
        with mock.patch.object(w, '_open_job', shown.append):
            wide.action.click()
        self.assertEqual(len(shown), 1)

    @linux_features
    def test_system_retry_runs_the_failed_job_again(self):
        w = self.win
        bad = SimpleNamespace(title="Installing Blue Prince", state='failed', active=False,
                              step="Failed \u2014 Unpacking stopped: not enough space",
                              progress=None, kind='install', name="Blue Prince",
                              detail="Unpacking stopped: not enough space",
                              ended=time.monotonic() - 30, argv=['nexus', '--install', 'bp'],
                              log=[], slug='bp', proc=None)
        sysw = self._system('wide', jobs=[bad])
        self.assertEqual(sysw.action.text(), "Retry")
        texts = [l.text() for l in sysw.findChildren(QLabel)]
        self.assertIn("Install failed: Blue Prince", texts)
        self.assertIn("Unpacking stopped: not enough space", texts)
        again = []
        with mock.patch.object(w, '_resubmit', lambda j, argv: again.append((j, argv))):
            sysw.action.click()
        self.assertEqual(again, [(bad, ['nexus', '--install', 'bp'])])

    @linux_features
    def test_system_proton_update_and_crash_buttons(self):
        w = self.win
        ge = {'default': 'GE-Proton10-25',
              'families': {'ge': {'update': True, 'latest': 'GE-Proton10-26'}}}
        sysw = self._system('small', ge=ge)
        self.assertEqual(sysw.action.text(), "Install GE-Proton10-26")
        with mock.patch.object(w.protonpage, '_install') as inst:
            sysw.action.click()
        inst.assert_called_once_with('latest')
        sysw = self._system('small', crash={'id': 'abc', 'kind': 'native-crash'})
        self.assertEqual(sysw.action.text(), "Report")
        with mock.patch.object(w, 'open_report') as rep:
            sysw.action.click()
        rep.assert_called_once_with('abc')
        sysw = self._system('small', disks=[{'path': '/mnt/games', 'used': 96, 'total': 100,
                                             'free': 4 * 10 ** 9}])
        self.assertEqual(sysw.action.text(), "Review")
        sysw.action.click()
        self.assertEqual(w.current(), w.SYSTEM)

    @linux_features
    def test_for_you_now_skips_what_system_says(self):
        """Say it once: while the System card shows the failing check, For you
        now leaves it out; with the card hidden it is back."""
        from nexus.gui.foryou import ForYouModel
        w = self.win
        self._system('wide', checks=[{'status': 'fail', 'title': 'Vulkan', 'id': 'vk'}])
        model = ForYouModel(w)
        self.assertEqual([m['id'] for m in model.compute() if m['kind'] == 'broken'], [])
        for i in w.prefs.dashboard:
            if i['id'] == 'system':
                i['hidden'] = True
        self.assertEqual(len([m for m in model.compute() if m['kind'] == 'broken']), 1)

    def test_system_state_changes_keep_the_grid_in_step(self):
        """w-165: the card grows from a line to tiles; the packed grid relayouts
        and its geometry equals what it placed."""
        w = self.win
        w._dash_timer.stop()
        w.go(w.HOME)
        sysw = self._system('wide')
        w._flush_dashboard()
        for state in ('ok', [{'status': 'fail', 'title': 'Vulkan'}], 'ok'):
            sysw = self._system('wide', checks=state)
            w._dash_timer.stop()
            w._flush_dashboard()
            for _ in range(4):
                QApplication.processEvents()
            dash = w.dashboard
            dash.layout().activate()
            top = dash.grid.geometry().y()
            for p in dash.placed:
                g = dash.widgets[p.id].geometry()
                self.assertAlmostEqual(g.y() - top, p.y, delta=1, msg=p)
                self.assertAlmostEqual(g.height(), p.h, delta=1, msg=p)
        self.assertEqual(sysw.tiles, [])

    def test_a_rescued_settings_file_is_told_once(self):
        """w-291: what is in use now, and where the damaged file went."""
        L = nx.LibraryPrefs
        self.addCleanup(setattr, L, 'rescued', None)
        from pathlib import Path
        kept = Path('/x/library.json.corrupt-1')
        with mock.patch.object(self.win, 'toast') as toast:
            for restored, words in ((True, "back as they were"), (False, "start fresh")):
                L.rescued = {'kept': kept, 'restored': restored}
                self.win._tell_rescued()
                self.assertIn(words, toast.call_args[0][0])
                self.assertIn(kept.name, toast.call_args[0][0])
            self.win._tell_rescued()
        self.assertEqual(toast.call_count, 2)

    def test_wishlist_widget(self):
        """w-163: Deals and Upcoming are one Wishlist card; sales and releases
        in one ranked list, each row saying why."""
        w = self.win
        w.config['gamedb_enabled'] = True
        w.prefs.dashboard = nx.dash_kind_defaults()
        price = {'currentStr': '€50', 'best': {'priceStr': '€40', 'category': 'keyshop'}}
        w.dealspage.res = {'configured': True, 'url': 'https://gdb.example', 'summary': {
            'upcoming': [{'appid': 1, 'title': 'Soon', 'releaseDate': '2099-01-02T00:00:00Z',
                          'releaseDateText': 'Jan 2, 2099', 'steamUrl': 'https://s/1',
                          'headerImage': 'none'}],
            'wishlist': [{'appid': 1, 'title': 'Soon', 'comingSoon': True, 'price': price},
                         {'appid': 2, 'title': 'Someday', 'comingSoon': True,
                          'releaseDateText': 'Q3 2099', 'price': None}]}}
        w.dealspage._loaded = True
        w.dashboard.relayout(force=True)
        w.dashboard.refresh(['deals'])
        self.assertNotIn('upcoming', w.dashboard.widgets)
        up = w.dashboard.widgets['deals']
        self.assertTrue(up.isVisibleTo(w.dashboard))
        rows = [r for r in up.findChildren(nx.ClickRow)]
        self.assertEqual(len(rows), 2)
        texts = [l.text() for l in up.findChildren(QLabel)]
        self.assertIn("€40 · keyshop", texts)           # Wide: store-art tiles
        self.assertIn("No price yet", texts)
        badges = [t.art.badges() for t in up.tiles.tiles]
        self.assertTrue(badges[0][0].startswith("in "), badges)
        self.assertEqual(badges[1], ["Q3 2099"])
        opened = []
        w.dealspage._open = opened.append
        rows[0].clicked.emit()
        self.assertEqual(opened, ['https://s/1'])
        w.go(w.UPCOMING)
        self.assertEqual((w.current(), w.dealspage.section()), (w.DEALS, 'upcoming'))
        w.config['gamedb_enabled'] = False
        w.dashboard.relayout(force=True)
        self.assertFalse(up.isVisibleTo(w.dashboard))       # no Game-db: no card

    def test_the_steam_wishlist_feeds_home_and_theatre_without_game_db(self):
        """w-292: the Wishlist card and Theatre's Discover read the Deals page,
        whichever wishlist it has."""
        from nexus.gui import window as winmod
        w = self.win
        w._dash_timer.stop()
        w.config['gamedb_enabled'] = False
        w.prefs.dashboard = [{'id': 'deals', 'size': 'small', 'hidden': False}]
        with mock.patch.object(winmod.localdeals, 'available', return_value=True), \
                mock.patch.object(w.dealspage, 'refresh'):
            w._sync_deals()
        w.dealspage.res = {'configured': True, 'url': None, 'source': 'steam', 'summary': {
            'wishlist': [{'appid': 11, 'title': 'Hades II', 'headerImage': None,
                          'steamUrl': 'https://store.steampowered.com/app/11/',
                          'price': {'onSale': True, 'cutPct': 30, 'currentStr': '€17'}}]}}
        w.dealspage._loaded = True
        w.dashboard.relayout(force=True)
        w.dashboard.refresh(['deals'])
        card = w.dashboard.widgets['deals']
        self.assertTrue(card.isVisibleTo(w.dashboard))
        self.assertEqual(card.needs_note(w), "")
        self.assertIn("-30% today", [x.text() for x in card.findChildren(QLabel)])
        with mock.patch.object(w.theatre.discover, 'set_data') as fed:
            w._feed_theatre_discover()
        self.assertTrue(fed.call_args[0][2]['gamedb_on'])
        with mock.patch.object(winmod.localdeals, 'available', return_value=False):
            w._sync_deals()                                  # no Steam account either
        w.dashboard.relayout(force=True)
        self.assertFalse(card.isVisibleTo(w.dashboard))
        self.assertIn("Steam or Game-db", card.needs_note(w))

    def test_friends_arriving_after_game_db_refill_the_wishlist(self):
        """w-163: the friend line comes with a Friends refresh, not only the
        next Game-db one."""
        w = self.win
        w._dash_timer.stop()
        w.config.update(gamedb_enabled=True, friends_enabled=True)
        w.prefs.dashboard = [{'id': 'deals', 'size': 'small', 'hidden': False}]
        w.dealspage.res = {'configured': True, 'url': 'https://gdb.example', 'summary': {
            'wishlist': [{'appid': 11, 'title': 'Hades II', 'headerImage': None,
                          'price': {'onSale': True, 'cutPct': 30, 'currentStr': '€17'}}]}}
        w.dealspage._loaded = True
        w.dashboard.relayout(force=True)
        w.dashboard.refresh(['deals'])
        card = w.dashboard.widgets['deals']
        texts = lambda: [x.text() for x in card.findChildren(QLabel)]    # noqa: E731
        self.assertNotIn("-30% today · Cara owns it", texts())
        fr = mock.Mock(owners=lambda a: [{'name': 'Cara'}] if a == 11 else [])
        with patch_gui('FRIENDS', fr):
            w.dashboard.refresh(['friends'])
            self.assertIn("-30% today · Cara owns it", texts())

    def test_wishlist_needs_game_db_in_customise_and_settings_opens(self):
        """w-163: with Game-db off the card is not on Home, and Customise lists it
        as "Needs Steam or Game-db · Open Settings" (no connect hint on Home)."""
        w = self.win
        w._dash_timer.stop()
        w.config['gamedb_enabled'] = False
        w.prefs.dashboard = nx.dash_kind_defaults()
        w.dashboard.relayout(force=True)
        d = w.dashboard
        self.assertFalse(d.widgets['deals'].isVisibleTo(d))
        self.assertFalse([b for b in d.widgets['deals'].findChildren(QPushButton)
                          if b.text() == "Open Settings"])
        d.set_editing(True)
        tile = d.gallery.tile('deals')
        self.assertEqual(tile.note.text(), "Needs Steam or Game-db · Open Settings")
        opened = []
        w._open_settings = lambda *a: opened.append(a)
        tile.face.click()
        self.assertEqual(opened, [('accounts', 'deals')])
        w.config['gamedb_enabled'] = True
        d._sync_gallery()
        self.assertEqual(tile.note.text(), "Deals and Upcoming, now one card")
        d.set_editing(False)

    def test_installed_marks_new(self):
        w = self.win
        games = fake_games()
        for g in games:
            g['added_at'] = '2026-09-01T10:00:00'
        w.prefs.dashboard = nx.dash_kind_defaults()
        w._on_library({'games': games, 'disks': []}, '')
        w.dashboard.refresh(['installed'])
        tiles = {t.game['slug']: t.mark_new for t in w.dashboard.widgets['installed']._tiles}
        self.assertEqual((tiles['alpha'], tiles['gamma']), (False, True))


def _sale(appid, title, cur, cut, low=False, hours=None):
    g = {'appid': appid, 'title': title, 'reviews': {'steamPercent': 90},
         'price': {'current': cur, 'currentStr': f"${cur:.2f}", 'onSale': True, 'cutPct': cut,
                   'atHistoricalLow': low}}
    if hours:
        g['hltb'] = {'main': hours}
    return g


def deals_home_res():
    """A Game-db answer for the Deals home (w-146), invented titles only."""
    return {'configured': True, 'url': None, 'fetched_at': time.time(), 'summary': {
        'currency': 'USD', 'region': 'US', 'radar': {'onSaleCount': 6}, 'wishlist': [
            _sale(101, 'Moss Lantern', 8.99, 70, low=True, hours=11),
            _sale(102, 'Tin Harbour', 9.99, 60, low=True, hours=9),
            _sale(103, 'Quiet Orbit', 13.99, 80, low=True, hours=21),
            _sale(104, 'Paper Comet', 5.99, 85),
            _sale(105, 'Glass Fable', 4.99, 90, low=True),
            _sale(106, 'Rust Choir', 7.99, 60, hours=6),
            {'appid': 107, 'title': 'Velvet Static',
             'price': {'current': 30, 'currentStr': '$30.00', 'onSale': False}}]},
        'genres': {'102': ['Role-playing (RPG)'], '103': ['Adventure']},
        'watch': {'dropped': [{'appid': 101, 'was': 14.99, 'now': 8.99},
                              {'appid': 104, 'was': 9.99, 'now': 5.99}],
                  'new_atl': [], 'since': time.time() - 3 * 86400},
        'repacks': {'101': {'slug': 'moss-lantern', 'title': 'Moss Lantern',
                            'url': 'https://fitgirl-repacks.site/moss-lantern/',
                            'confidence': 'exact'}},
        'owned_appids': []}


CATALOGUE = {'rows': [
    {'slug': 'moss-lantern', 'title': 'Moss Lantern', 'tail': 'v1.2 + DLC', 'date': '2026-11-10',
     'hv': False, 'older': 0, 'keys': ['moss lantern'], 'marks': ['wishlist'], 'appid': 101},
    {'slug': 'lantern-keeper-2', 'title': 'Lantern Keeper 2', 'tail': 'Deluxe Edition',
     'date': '2026-11-12', 'hv': True, 'older': 1, 'keys': ['lantern keeper 2'], 'marks': []},
    {'slug': 'lantern-keeper', 'title': 'Lantern Keeper', 'tail': 'Build 41',
     'date': '2025-02-01', 'hv': False, 'older': 0, 'keys': ['lantern keeper'],
     'marks': ['steam'], 'appid': 900},
    {'slug': 'harbour-days', 'title': 'Harbour Days', 'tail': '', 'date': '2026-11-14',
     'hv': False, 'older': 0, 'keys': ['harbour days'], 'marks': ['nexus']}],
    'count': 5, 'synced_at': time.time() - 7200, 'building': False}


@unittest.skipIf(nx is None, "PyQt6 not available")
class Deals(unittest.TestCase):
    """The Deals home, search and pad (w-146)."""
    setUpClass = classmethod(Window.setUpClass.__func__)
    tearDownClass = classmethod(Window.tearDownClass.__func__)
    setUp, tearDown = Window.setUp, Window.tearDown

    def _home(self, width=1400, taste=(('RPG', 600, 'Owned Quest'),), res=None):
        w = self.win
        w.resize(width, 850)
        d = w.dealspage
        d.set_gamedb(True)                # the Game-db sections (Free alone is tested below)
        d._section, d._view, d._filter, d._sort, d._hide_owned, d._query = (
            'deals', 'home', 'sale', 'best', False, '')
        d.set_taste(list(taste))
        d.res = res or deals_home_res()
        d._loaded = True
        with mock.patch.object(d, 'load_catalogue'):
            w.go(w.DEALS)
        d._render()
        QApplication.processEvents()
        return d

    # ---- w-191: Free, with and without Game-db ----
    def _free_win(self, gamedb_on):
        w = self.win
        w.config = {**w.config, 'gamedb_enabled': gamedb_on}
        d = w.dealspage
        d._free_loaded, d._free_busy = True, False
        d.free_res = {'items': [{'id': 1, 'title': 'Epic One', 'store': 'epic',
                                 'stores': ['epic'], 'store_label': 'Epic', 'worth': None,
                                 'image': None, 'url': 'https://www.gamerpower.com/open/1',
                                 'ends_at': None}],
                      'fetched_at': time.time(), 'stale': False, 'error': None}
        return d

    def test_a_steam_account_brings_deals_and_upcoming_without_gamedb(self):
        from nexus import localdeals
        d = self._free_win(True)
        d.set_gamedb(True)
        calls = []
        self.win.config['gamedb_enabled'] = False
        with mock.patch.object(d, 'load_catalogue'), \
                mock.patch.object(localdeals, 'available', lambda: True), \
                patch_gui('cli_json', lambda args, cb, *_a: calls.append(args)):
            self.win._sync_deals()
            d.refresh(force=True)
        seg = d.seg
        for k in ('deals', 'upcoming'):
            self.assertTrue(seg.item(k).isVisibleTo(d.tabs), k)
        self.assertFalse(seg.item('backlog').isVisibleTo(d.tabs))   # Game-db only
        self.assertTrue(d.connect_line.isHidden())
        self.assertIn(['--gamedb', '--json', '--refresh'], calls)    # the CLI says where from
        d.res = {'configured': True, 'source': 'steam', 'itad': True, 'fetched_at': time.time(),
                 'summary': {'region': 'US', 'wishlist': [], 'radar': {'onSaleCount': 2}}}
        d._sync_tags()
        self.assertIn("from your Steam wishlist", d.status.text())
        self.assertFalse(d.itad_link.isHidden())                     # ITAD's terms: a link
        d.res['partial'] = {'loaded': 3, 'total': 9}
        d._sync_tags()
        self.assertIn("3 of 9 loaded", d.status.text())
        from nexus.gui import deals as gd
        links = gd.deal_links({'appid': 1, 'itadUrl': 'https://isthereanydeal.com/steam/app/1/'},
                              'wishlist', None, set())[2]
        self.assertIn(("View on IsThereAnyDeal", 'https://isthereanydeal.com/steam/app/1/'), links)
        d.set_gamedb(False, False)                                   # the account goes away
        self.assertEqual(d.section(), 'free')

    def test_deals_tab_shows_free_only_without_gamedb(self):
        d = self._free_win(True)
        d.set_gamedb(True)
        d._section = 'upcoming'
        calls = []
        self.win.config['gamedb_enabled'] = False
        with mock.patch.object(d, 'load_catalogue'), \
                patch_gui('cli_json', lambda args, cb, *_a: calls.append(args)):
            self.win._sync_deals()
            self.assertFalse(self.win.nav[self.win.DEALS].isHidden())     # always there
            self.win.go(self.win.DEALS)
            QApplication.processEvents()
            d.refresh(force=True)
        self.assertEqual(d.section(), 'free')
        seg = d.seg
        self.assertTrue(seg.item('free').isVisibleTo(d.tabs))
        for k in ('deals', 'upcoming', 'backlog'):
            self.assertFalse(seg.item(k).isVisibleTo(d.tabs), k)
        self.assertFalse(d.connect_line.isHidden())
        self.assertIn("need Game-db", d.connect_line.findChild(QLabel).text())
        self.assertEqual([a for a in calls if '--gamedb' in a], [])       # Game-db is not asked
        self.assertIn(['--freebies', '--json', '--refresh'], calls)
        self.assertEqual([c.item['id'] for c in d._cards], [1])
        got = []
        d.open_settings.connect(lambda: got.append(1))
        d.connect_btn.click()
        self.assertEqual(got, [1])
        self.win.config['gamedb_enabled'] = True
        self.win._sync_deals()
        self.assertEqual(d.section(), 'upcoming')                          # what you had
        self.assertTrue(seg.item('deals').isVisibleTo(d.tabs))
        self.assertTrue(d.connect_line.isHidden())

    def test_section_restored_to_free_when_gamedb_off(self):
        d = self._free_win(True)
        d.set_gamedb(True)
        d.prefs.deals_state = {}
        d._section = 'upcoming'
        saved = []
        with mock.patch.object(d.prefs, 'save', lambda: saved.append(dict(d.prefs.deals_state))):
            d.set_gamedb(False)
            self.assertEqual(d.section(), 'free')
            d._toggle_service('gog')                       # any save while Game-db is off
            self.assertEqual(saved[-1]['section'], 'upcoming')    # the real one is kept
            d.set_gamedb(True)
        self.assertEqual(d.section(), 'upcoming')

    # ---- slice 4: the home ----
    def test_home_shows_for_you_chips_and_shelves(self):
        d = self._home()
        self.assertEqual(d.view(), 'home')
        self.assertIs(self.win.topbar.page_tabs(), d.tabs)        # tabs ride in the top bar
        self.assertFalse(d.home.isHidden())
        picks = d.home.for_you_cards
        self.assertEqual(len(picks), 3)
        self.assertEqual(picks[0].item['appid'], 102)              # the RPG one first
        self.assertEqual(picks[0].reason.text(),
                         "Because you play a lot of RPG (Owned Quest)")
        self.assertIn("Top rated on your wishlist", picks[1].reason.text())
        self.assertEqual([c.text() for c in d.home.jump_chips],
                         ["All-time lows  4", "Under 10  5", "75% off or more  3",
                          "Short, under 10 h  2"])
        self.assertEqual(list(d.home.shelves), ['atl', 'under', 'big', 'short'])
        atl = d.home.shelves['atl']
        self.assertEqual(atl.count.text(), "4")
        self.assertTrue(atl.visible_cards())
        self.assertTrue(all(c.item['price']['atHistoricalLow'] for c in atl.visible_cards()))
        self.assertEqual(d._cards, [])                             # no See all grid built
        self.assertFalse(hasattr(d, 'spot'))                       # the spotlight left
        # Tiles share the shelf's row: one row, columns from the viewport.
        rows = {c.y() for c in atl.visible_cards()}
        self.assertEqual(len(rows), 1)

    def test_rail_folds_below_1100_on_viewport_resize(self):
        d = self._home(1400)
        self.assertTrue(d.rail.isVisibleTo(d))
        self.assertFalse(d.watch_btn.isVisibleTo(d))
        self.assertEqual(d.rail.width(), nx.deals_home.RAIL_W)
        names = [r.title for r in d.rail.rows('dropped')]
        self.assertEqual(names, ["Moss Lantern", "Paper Comet"])
        self.assertIn("None today", d.rail.quiet('new_atl'))
        self.win.resize(1000, 850)
        QApplication.processEvents()
        self.assertFalse(d.rail.isVisibleTo(d))
        self.assertTrue(d.watch_btn.isVisibleTo(d))
        self.assertEqual(d.watch_btn.text(), "Price watch  2")
        self.win.resize(1400, 850)
        QApplication.processEvents()
        self.assertTrue(d.rail.isVisibleTo(d))
        self.assertFalse(d.watch_btn.isVisibleTo(d))

    def test_see_all_opens_grid_with_filter(self):
        d = self._home()
        d._sort = 'price'
        with mock.patch.object(d, '_save_state'):
            d.home.shelves['under'].see_all_btn.click()
            self.assertEqual(d.view(), 'grid')
            self.assertEqual((d._filter, d._sort), ('under', 'price'))
            self.assertEqual([c.item['appid'] for c in d._cards], [105, 104, 106, 101, 102])
            self.assertTrue(d.home.isHidden())
            self.assertFalse(d.back_btn.isHidden())
            chips = [b.text() for b in d.sub_host.findChildren(QPushButton) if not b.isHidden()]
            self.assertIn("All-time low  4", chips)                # today's chips stay
            self.assertTrue(d.back())
            self.assertEqual(d.view(), 'home')
            self.assertFalse(d.back())

    def test_owned_tiles_dimmed(self):
        res = deals_home_res()
        res['owned_appids'] = [105]
        d = self._home(res=res)
        tiles = [c for s in d.home.shelves.values() for c in s.cards if c.item['appid'] == 105]
        self.assertTrue(tiles)
        for c in tiles:
            self.assertTrue(c.property('dimmed'))
            self.assertIn("Owned", c.art.badges())
        d.owned_chip.setChecked(True)
        self.assertFalse([c for s in d.home.shelves.values() for c in s.cards
                          if c.item['appid'] == 105])

    # ---- slice 5: the FitGirl search ----
    def _with_catalogue(self):
        d = self._home()
        with patch_gui('cli_json', lambda args, cb, *_a, **_k: cb(
                json.loads(json.dumps(CATALOGUE)) if args[0] == '--repack-catalogue'
                else None, None)):
            d._cat_busy = False
            d.load_catalogue()
        return d

    def test_scope_chip_hidden_when_repacks_off(self):
        d = self._with_catalogue()
        self.assertFalse(d.scope.isHidden())
        self.assertEqual(d.search.placeholderText(), "Search by title")
        self.assertEqual([r.title for r in d.rail.rows('newest')],
                         ["Harbour Days", "Lantern Keeper 2", "Moss Lantern"])
        d.set_repacks(False)
        self.assertTrue(d.scope.isHidden())
        self.assertEqual(d.search.placeholderText(), "Search your wishlist")
        d.set_repacks(True)
        self.assertFalse(d.scope.isHidden())

    def test_typing_filters_without_cli_calls(self):
        d = self._with_catalogue()
        asked = []
        with patch_gui('cli_json', lambda args, *_a, **_k: asked.append(args)):
            d.search.setFocus()
            d.search.setText("lantern")
            d._search_timer.timeout.emit()
            d.search.setText("lantern keeper")
            d._search_timer.timeout.emit()
        self.assertEqual(asked, [])
        self.assertTrue(d.suggest.isVisible())
        self.assertIs(d.suggest.parentWidget(), d)
        self.assertEqual(d.suggest.kinds, [('fitgirl', 'Lantern Keeper 2'),
                                           ('fitgirl', 'Lantern Keeper'),
                                           ('all', 'See all 2 FitGirl results')])
        d.search.setText("lantern")
        d._search_timer.timeout.emit()
        self.assertEqual([k for k, _t in d.suggest.kinds], ['wish', 'fitgirl', 'fitgirl', 'all'])
        self.assertIs(self.win.spatial.move(d.search, Qt.Key.Key_Down), d.suggest.rows[0])

    def test_see_all_opens_results_grouped(self):
        d = self._with_catalogue()
        d.search.setFocus()
        d.search.setText("lantern")
        d._search_timer.timeout.emit()
        d.suggest.rows[-1].clicked.emit()                       # See all 3
        self.assertEqual(d.view(), 'results')
        self.assertEqual(d.title.text(), "FitGirl results")
        self.assertEqual(d.results.headings, ["ON YOUR WISHLIST  1",
                                              "ON FITGIRL, NOT ON YOUR WISHLIST  2"])
        self.assertEqual(d.tag_count.text(), "3 for “lantern”")
        rows = d.results.rows
        self.assertEqual([r.title for r in rows], ["Moss Lantern", "Lantern Keeper 2",
                                                   "Lantern Keeper"])
        d.results.hide_have.setChecked(True)                    # Owned on Steam goes
        self.assertEqual([r.title for r in d.results.rows], ["Moss Lantern", "Lantern Keeper 2"])
        page = {'repack_size': '3.1 GB', 'original_size': '5.6 GB', 'size_bytes': 3 << 30,
                'original_bytes': 6 << 30, 'free_bytes': 200 << 30, 'magnets': 1,
                'client': 'transmission', 'dest': '/dl'}
        asked = []
        with patch_gui('cli_json', lambda a, cb, *_x, **_k: (asked.append(a), cb(page, None))):
            d.results.rows[1].clicked.emit()
        self.assertEqual(asked, [['--repack-page', 'lantern-keeper-2', '--json']])
        self.assertIsNotNone(d.results.rows[1].panel)
        texts = [b.text() for b in d.results.rows[1].panel.findChildren(QPushButton)]
        self.assertEqual(texts, ["Get it", "Download only", "Open page"])
        self.assertTrue(d.back())
        self.assertEqual(d.view(), 'home')

    # ---- slice 6: pad ----
    def test_pad_moves_shelf_to_rail(self):
        d = self._home(1400)
        self.win.input.set('pad')
        last = d.home.shelves['atl'].visible_cards()[-1]
        nxt = self.win.spatial.move(last, Qt.Key.Key_Right)
        self.assertTrue(d.rail.isAncestorOf(nxt), nxt)
        chip = d.home.jump_chips[0]
        down = self.win.spatial.move(chip, Qt.Key.Key_Down)
        self.assertIn(down, d.home.all_cards() + [w for w in d.home.findChildren(QPushButton)])
        # Folded, the price watch is a sheet on a pad, not a popover.
        self.win.resize(1000, 850)
        QApplication.processEvents()
        d.watch_btn.click()
        self.assertTrue(self.win.sheet.isVisible())
        rows = [b.text() for b in self.win.sheet.findChildren(QPushButton)
                if b.objectName() == 'SheetRow']
        self.assertEqual(rows, ["Moss Lantern", "Paper Comet"])
        self.win.sheet.close_sheet()

    def test_pad_b_leaves_results(self):
        d = self._with_catalogue()
        self.win.input.set('pad')
        self.assertTrue(d.open_results('lantern'))
        d.results.rows[0].setFocus()
        self.win._escape()                                       # B
        self.assertEqual(d.view(), 'home')
        self.assertEqual(self.win.current(), self.win.DEALS)    # not Home
        d.see_all('atl')
        self.win._escape()
        self.assertEqual(d.view(), 'home')
        self.win._escape()                                       # then the page, as before
        self.assertEqual(self.win.current(), self.win.HOME)


GE = {'update': True, 'latest': 'GE-Proton10-25'}
ONE_FRIEND = {'friends_now': [{'slug': 'steam-1', 'title': 'Beta', 'people': [{'name': 'Ana'}],
                                'minutes': 40}]}


def fyn_inputs(games, n=7):
    """For you now's inputs for a test window: a drive nearly out of space,
    a running install, a friend in Beta, two wishlist deals, Gamma's update
    and a failing health check (7 moments, the same with or without the
    Proton feature; `n` keeps the first n sources). Without 'games', the
    window's games come without Gamma's update."""
    sources = [
        ('disks', [{'path': '/mnt/games', 'total': 1000, 'free': 20}]),
        ('jobs', [{'kind': 'install', 'slug': 'hk', 'title': 'Hollow', 'active': True,
                   'progress': 62, 'step': 'Unpacking'}]),
        ('friends_now', [{'slug': 'steam-1', 'title': 'Beta', 'people': [{'name': 'Ana'}],
                          'minutes': 40}]),
        ('deals', [{'appid': 901, 'title': 'Wish A',
                    'price': {'currentStr': '9.99', 'cutPct': 60, 'onSale': True,
                              'atHistoricalLow': True}},
                   {'appid': 902, 'title': 'Wish B',
                    'price': {'currentStr': '19.99', 'cutPct': 30, 'onSale': True,
                              'atHistoricalLow': False}}]),
        ('games', games),
        ('checks', [{'id': 'prefix', 'title': 'A prefix is broken', 'status': 'fail'}]),
    ]
    out = {'alert_settings': {'sale': True, 'sale_min_cut': 10, 'atl': True,
                                              'fitgirl': True}}
    for key, value in sources[:n]:
        out[key] = value
    return out


@unittest.skipIf(nx is None, "PyQt6 not available")
class SayItOnceHome(unittest.TestCase):
    """w-162: widgets_say reads only the widgets that are shown on Home."""

    def test_widgets_say_follows_what_is_shown(self):
        from types import SimpleNamespace
        from nexus.gui.dashboard import widgets_say
        items = nx.dash_kind_defaults()
        hub = SimpleNamespace(prefs=SimpleNamespace(dashboard=items))
        with mock.patch('nexus.gui.home_facts.system_covers', lambda h: ('disk',)):
            say = widgets_say(hub)
            self.assertEqual((say['skip'], say['skip_kinds'], say['default_off'], say['one']),
                             (('disk',), ('friends',), ('idle',), ('update',)))
            for it in items:
                it['hidden'] = it['id'] in ('friends', 'updates', 'stage')
            say = widgets_say(hub)
            self.assertEqual((say['skip_kinds'], say['default_off'], say['one']), ((), (), ()))


class ForYou(unittest.TestCase):
    """For you now on Home (w-89): the pill on the Stage, its list, the
    Strip, Customise, and the pad path. Moments come from the real ranking
    over fake inputs (moments_inputs is the only thing faked)."""
    setUpClass = classmethod(Window.setUpClass.__func__)
    tearDownClass = classmethod(Window.tearDownClass.__func__)
    setUp = Window.setUp
    tearDown = Window.tearDown

    def _fyn(self, n=7, style='stage', stage=None, inputs=None):
        w = self.win
        w.prefs.dashboard = nx.dash_kind_defaults()                    # not the user's own layout
        next(i for i in w.prefs.dashboard if i['id'] == 'foryou')['style'] = style
        if stage:
            next(i for i in w.prefs.dashboard if i['id'] == 'stage').update(stage)
        w.prefs.snoozes, w.prefs.quiet_until, w.prefs.kinds_off = {}, None, []
        # These tests are about the moments, not the say-it-once rule (w-162):
        # Friends and Updates ready off Home, idle switched on.
        for it in w.prefs.dashboard:
            if it['id'] in ('friends', 'updates'):
                it['hidden'] = True
        w.prefs.kinds_on = ['idle']
        self._inputs = inputs if inputs is not None else fyn_inputs(w._games, n)
        p = mock.patch('nexus.gui.foryou.moments_inputs', lambda hub: {
            'games': [dict(g, update_pending=False) for g in hub._games], **self._inputs})
        p.start()
        self.addCleanup(p.stop)
        w.go(w.HOME)
        w.dashboard.refresh()
        self._flush()               # the Cinematic default built its own Strip first (w-92)
        return w, w.dashboard.foryou

    def _focus(self, widget):
        self.win.activateWindow()
        widget.setFocus()
        QApplication.processEvents()
        if QApplication.focusWidget() is not widget:
            self.skipTest("offscreen gave no focus")

    @staticmethod
    def _flush():
        from PyQt6.QtCore import QEvent
        QApplication.processEvents()
        QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)

    def _key(self, widget, key):
        from PyQt6.QtGui import QKeyEvent
        from PyQt6.QtCore import QEvent
        widget.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, key, Qt.KeyboardModifier.NoModifier))
        QApplication.processEvents()

    def _move(self, key):
        cur = QApplication.focusWidget()
        nxt = self.win.spatial.move(cur, key)
        self.assertIsNotNone(nxt, f"nothing {key} of {cur}")
        nxt.setFocus()
        QApplication.processEvents()
        return nxt

    def test_quiet_shows_a_notice_and_show_now_ends_it(self):
        """w-107 (GitHub #1): Quiet until tomorrow leaves a notice on the
        pill with Show now (no ✕, no Not now); Show now brings all back."""
        w, fy = self._fyn()
        before = [m['id'] for m in fy.moments]
        fy._quiet()
        self._flush()
        self.assertIsNotNone(w.prefs.quiet_until)
        self.assertEqual([m['kind'] for m in fy.moments if m['kind'] != 'broken'], ['quiet'])
        self.assertFalse(fy.pill.isHidden())
        top = fy.pill.moments[0]
        if top['kind'] == 'quiet':
            self.assertTrue(fy.pill.x.isHidden())
            self.assertEqual(fy.pill.act.text(), "Show now")
        fy.model.not_now(next(m for m in fy.moments if m['kind'] == 'quiet'))
        self.assertIsNotNone(w.prefs.quiet_until)                     # can't be snoozed
        fy._act(next(m for m in fy.moments if m['kind'] == 'quiet'))
        self._flush()
        self.assertIsNone(w.prefs.quiet_until)
        self.assertEqual([m['id'] for m in fy.moments], before)

    def test_snoozed_moments_come_back_from_kinds(self):
        """w-107: "N snoozed · Show again" in Customise → Kinds… undoes Not now."""
        w, fy = self._fyn()
        before = [m['id'] for m in fy.moments]
        fy._not_now(fy.moments[0])
        self._flush()
        self.assertEqual(fy.model.snoozed(), 1)
        self.assertNotIn(before[0], [m['id'] for m in fy.moments])
        fy.kinds_open = True
        fy._draw()
        again = fy._chips['snoozed']
        self.assertEqual(again.text(), "1 snoozed · Show again")
        again.click()
        self._flush()
        self.assertEqual(w.prefs.snoozes, {})
        self.assertEqual([m['id'] for m in fy.moments], before)
        self.assertNotIn('snoozed', fy._chips)

    def test_pill_ink_follows_the_stage_background(self):
        """w-90: off the art (gradient, Plain) the pill and list are on the
        card surface, so their glyphs go muted; back on the art, on_art."""
        w, fy = self._fyn(stage={'bg': 'gradient'})
        self.assertFalse(fy.pill.isHidden())
        self.assertEqual(fy.pill.ink, 'muted')
        self.assertEqual(fy.list.btn_quiet._glyph_spec[2], 'muted')
        chev = fy.pill.chevron
        self.assertGreaterEqual(fy.pill.body.layout().indexOf(chev), 0)
        self.assertFalse(chev.isHidden())                          # several moments
        fy.open_list()
        self.assertTrue(fy.list_open())
        fy.close_list()
        w.dashboard._edit('stage', 'bg')                           # Plain
        self.assertEqual(fy.pill.ink, 'muted')
        w.dashboard._edit('stage', 'bg')                           # Game art
        self.assertEqual(fy.pill.ink, 'on_art')
        self.assertEqual(fy.list.btn_quiet._glyph_spec[2], 'on_art')
        self._flush()
        self.assertFalse(fy.pill.chevron.isHidden())
        self.assertIs(fy.pill.chevron.parentWidget(), fy.pill.body)

    # ---- states ----
    def test_no_moments_no_pill_and_play_row_as_today(self):
        w, fy = self._fyn(inputs={})
        art = w.dashboard.stage.art
        self.assertEqual(fy.moments, [])
        self.assertTrue(fy.pill.isHidden())
        self.assertFalse(fy.isVisibleTo(w.dashboard))            # On stage takes no cell
        self.assertGreaterEqual(art.actions.indexOf(fy.pill), 0)  # kept in the row, hidden
        fy.open_list()
        self.assertFalse(fy.list_open())

    def test_one_moment_pill_has_not_now_and_no_list(self):
        w, fy = self._fyn(inputs=ONE_FRIEND)
        pill = fy.pill
        self.assertEqual(len(fy.moments), 1)
        self.assertFalse(pill.isHidden())
        self.assertEqual(pill.kicker.text(), "FOR YOU NOW")
        self.assertEqual(pill.title.text(), "Ana in Beta")
        self.assertEqual(pill.act.text(), "Launch")              # never a bare Play
        self.assertFalse(pill.x.isHidden())
        self.assertTrue(pill.chevron.isHidden())
        self.assertEqual(pill.body.focusPolicy(), Qt.FocusPolicy.NoFocus)
        fy.toggle_list()
        self.assertFalse(fy.list_open())

    def test_many_moments_pill(self):
        w, fy = self._fyn()
        art, pill = w.dashboard.stage.art, fy.pill
        ms = fy.moments
        self.assertEqual(len(ms), 7)
        self.assertEqual(ms[0]['kind'], 'broken')
        self.assertFalse(pill.isHidden())
        self.assertIs(pill.parentWidget(), art)
        self.assertEqual(art.actions.indexOf(pill), art.actions.count() - 1)   # at the end
        self.assertEqual(pill.kicker.text(), "FOR YOU NOW  ·  7")
        self.assertEqual(pill.title.text(), ms[0]['title'])
        self.assertEqual(pill.act.text(), "Open")
        self.assertTrue(pill.x.isHidden())
        self.assertFalse(pill.chevron.isHidden())
        self.assertEqual(pill.height(), max(STAGE_BTN_H, art.btn.sizeHint().height()))
        self.assertLessEqual(pill.maximumWidth(), 440)
        self.assertNotIn("Play", [m['action']['label'] for m in ms])
        self.assertFalse(fy.isVisibleTo(w.dashboard))
        self.assertFalse(fy.list_open())                         # never opens on its own

    def test_list_grows_up_out_of_the_pill(self):
        w, fy = self._fyn()
        art, pill = w.dashboard.stage.art, fy.pill
        corner = pill.mapTo(art, pill.rect().bottomRight())
        fy.open_list()
        QApplication.processEvents()
        lst = fy.list
        self.assertTrue(fy.list_open())
        self.assertTrue(pill.isHidden())                          # the list takes its place
        self.assertIs(lst.parentWidget(), art)
        self.assertFalse(lst.isWindow())
        self.assertEqual(lst.geometry().bottomRight(), corner)
        self.assertGreaterEqual(lst.y(), SP['3'])
        self.assertEqual(lst.width(), 440)
        self.assertEqual(len(lst.order), 5)
        self.assertEqual(lst.btn_more.text(), "2 more")
        self.assertEqual(lst.kicker.text(), "FOR YOU NOW  ·  7")
        self.assertIs(w.nav_scope(), lst)
        lst.show_more()
        self.assertEqual(len(lst.order), 7)
        self.assertTrue(lst.btn_more.isHidden())
        self.assertEqual(lst.geometry().bottomRight(), corner)
        w._escape()
        self.assertFalse(fy.list_open())
        self.assertFalse(pill.isHidden())
        self.assertIs(w.nav_scope(), w)

    def test_pad_path(self):
        from nexus.gui.moments import is_snoozed
        w, fy = self._fyn()
        art, pill = w.dashboard.stage.art, fy.pill
        self._focus(art.btn_more)
        self.assertIs(self._move(Qt.Key.Key_Right), pill.body)   # Right from More: the pill
        self.assertIs(self._move(Qt.Key.Key_Right), pill.act)
        self.assertIs(self._move(Qt.Key.Key_Left), pill.body)
        self.assertIs(self._move(Qt.Key.Key_Left), art.btn_more)  # not the Continue row
        pill.body.setFocus()
        self._key(pill.body, Qt.Key.Key_Return)                   # A
        lst = fy.list
        self.assertTrue(fy.list_open())
        rows = [lst.rows[i] for i in lst.order]
        self.assertIs(QApplication.focusWidget(), rows[0].act)    # on row 0's action
        self.assertIs(w.default_focus(), rows[0].act)
        self.assertIs(self._move(Qt.Key.Key_Down), rows[1].act)
        self.assertIs(self._move(Qt.Key.Key_Right), rows[1].x)
        self.assertIs(self._move(Qt.Key.Key_Left), rows[1].act)
        self.assertIs(self._move(Qt.Key.Key_Up), rows[0].act)
        self._move(Qt.Key.Key_Down)
        gone = rows[1].m
        rows[1].x.setFocus()
        rows[1].x.click()                                         # Not now
        QApplication.processEvents()
        self.assertIs(QApplication.focusWidget(), rows[2].act)    # moved before it hid
        self.assertNotIn(gone['id'], lst.order)
        self.assertTrue(is_snoozed(w.prefs.snoozes, gone['snooze_key'], datetime.now()))
        self.assertEqual(len(fy.moments), 6)
        self.assertTrue(fy.list_open())
        w._escape()                                               # B
        self.assertFalse(fy.list_open())
        self.assertIs(QApplication.focusWidget(), pill.body)      # back on the pill

    def test_not_now_on_the_last_row_and_until_one_is_left(self):
        w, fy = self._fyn(n=3)                    # broken, running, friends
        fy.open_list()
        lst = fy.list
        self._focus(lst.rows[lst.order[-1]].act)
        lst.rows[lst.order[-1]].x.click()
        QApplication.processEvents()
        self.assertIs(QApplication.focusWidget(), lst.rows[lst.order[-1]].act)  # the one before
        lst.rows[lst.order[-1]].x.click()
        QApplication.processEvents()
        self.assertEqual(len(fy.moments), 1)
        self.assertFalse(fy.list_open())                          # one left: no list
        self.assertFalse(fy.pill.isHidden())
        self.assertIs(QApplication.focusWidget(), fy.pill.act)
        fy.pill.x.click()
        QApplication.processEvents()
        self.assertEqual(fy.moments, [])
        self.assertTrue(fy.pill.isHidden())
        self.assertIs(QApplication.focusWidget(), w.dashboard.stage.art.btn_more)

    def test_collapsed_on_home_show_and_leaving_home(self):
        w, fy = self._fyn()
        fy.open_list()
        w.go(w.LIBRARY)
        self.assertFalse(fy.list_open())
        w.go(w.HOME)
        fy.open_list()
        w.go(w.HOME)                                              # shown again: collapsed
        self.assertFalse(fy.list_open())
        fy.open_list()
        w.dashboard.set_editing(True)
        self.assertFalse(fy.list_open())
        w.dashboard.set_editing(False)
        w.dashboard.refresh()
        self.assertFalse(fy.list_open())

    def test_click_outside_closes(self):
        from PyQt6.QtCore import QEvent, QPointF
        from PyQt6.QtGui import QMouseEvent
        w, fy = self._fyn()
        fy.open_list()
        btn = w.dashboard.stage.art.btn_details
        pos = QPointF(5, 5)
        ev = QMouseEvent(QEvent.Type.MouseButtonPress, pos, btn.mapToGlobal(pos),
                         Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton,
                         Qt.KeyboardModifier.NoModifier)
        fy.list.eventFilter(btn, ev)
        QApplication.processEvents()
        self.assertFalse(fy.list_open())
        fy.open_list()
        row = fy.list.rows[fy.list.order[0]]
        ev = QMouseEvent(QEvent.Type.MouseButtonPress, pos, row.mapToGlobal(pos),
                         Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton,
                         Qt.KeyboardModifier.NoModifier)
        fy.list.eventFilter(row, ev)
        QApplication.processEvents()
        self.assertTrue(fy.list_open())                           # inside: stays

    def test_live_update_keeps_rows_and_focus(self):
        w, fy = self._fyn()
        fy.open_list()
        lst = fy.list
        running = next(i for i in lst.order if i.startswith('running:'))
        row = lst.rows[running]
        self._focus(row.act)
        self._inputs['jobs'] = [dict(self._inputs['jobs'][0], progress=70)]
        w.dashboard.refresh(['system'])                           # job output
        self.assertIs(lst.rows[running], row)                     # same row, new text
        self.assertIn("70%", row.why.text())
        self.assertIs(QApplication.focusWidget(), row.act)
        self.assertTrue(fy.list_open())

    def test_moving_the_stage_asks_again(self):
        w, fy = self._fyn(inputs={'friends_now': [
            {'slug': 'alpha', 'title': 'Alpha', 'people': [{'name': 'Ana'}], 'minutes': 5},
            {'slug': 'steam-1', 'title': 'Beta', 'people': [{'name': 'Ben'}], 'minutes': 5}]})
        stage = w.dashboard.stage
        self.assertEqual(stage.art.game['slug'], 'alpha')
        self.assertEqual([m['key'] for m in fy.moments], ['steam-1'])   # never the Stage's game
        stage._follow(w.game('steam-1'))
        w._flush_dashboard()
        self.assertEqual([m['key'] for m in fy.moments], ['alpha'])

    def test_quiet_and_snoozes_survive_a_new_window(self):
        path = nx.LibraryPrefs.PATH
        before = path.read_bytes() if path.exists() else None
        self.addCleanup(lambda: path.write_bytes(before) if before is not None
                        else path.unlink(missing_ok=True))
        with mock.patch.object(nx.LibraryPrefs, 'save', type(self)._saved[1]):
            w, fy = self._fyn()
            first = next(m for m in fy.moments if m['kind'] == 'running')
            fy.model.not_now(first)
            self.assertNotIn(first['id'], [m['id'] for m in fy.moments])
            fy.list.quiet.emit()
            self.assertEqual([m['kind'] for m in fy.moments],
                             ['broken'] * 2 + ['quiet'])          # problems show, then w-107's notice
            w2 = nx.MainWindow()
            self.addCleanup(drop, w2)
            self.assertIn(first['snooze_key'], w2.prefs.snoozes)
            self.assertIsNotNone(w2.prefs.quiet_until)
            w2.prefs.dashboard = nx.dash_default()
            w2._on_library({'games': fake_games(), 'disks': []}, '')
            w2.dashboard.refresh()
            self.assertEqual([m['kind'] for m in w2.dashboard.foryou.moments],
                             ['broken'] * 2 + ['quiet'])
            w2.prefs.clear_quiet()
            w2.dashboard.refresh(['foryou'])
            ids = [m['id'] for m in w2.dashboard.foryou.moments]
            self.assertNotIn(first['id'], ids)                    # still snoozed
            self.assertGreater(len(ids), 1)
            w2.close()
            stop_leftovers(w2.jobs)

    @linux_features
    def test_actions_go_where_they_are_handled(self):
        w, fy = self._fyn(inputs=dict(fyn_inputs(self.win._games), proton=GE))
        calls = []
        rec = (lambda name: lambda *a, **k: calls.append((name, a)))
        with mock.patch.object(w, 'go', rec('go')), \
                mock.patch.object(w, '_open_job', rec('job')), \
                mock.patch.object(w, 'on_game_action', rec('game')), \
                mock.patch.object(w, '_show_fitgirl_deals', rec('fitgirl')), \
                mock.patch.object(w, 'run', rec('run')), \
                mock.patch.object(w, '_reveal_game', rec('reveal')), \
                mock.patch.object(w.dealspage, 'show_section', rec('section')):
            by = {m['kind'] + ':' + (m['sub'] or ''): m for m in fy.moments}
            w.moment_action(by['broken:disk'])
            w.moment_action(by['broken:health'])
            w.moment_action(by['running:'])                       # no Job: Activity
            w.moment_action(by['friends:'])
            w.moment_action(by['store:atl'])
            w.moment_action(by['update:proton'])
            w.moment_action(by['update:'])                        # Gamma: a store update
            w.moment_action({'action': {'id': 'open_health', 'arg': None}})
            w.moment_action({'action': {'id': 'open_deals', 'arg': 7}, 'sub': 'fitgirl'})
            w.moment_action({'action': {'id': 'open_job', 'arg': 'torrent-abc'}})
        self.assertEqual(calls, [
            ('go', (w.STORAGE,)), ('go', (w.HEALTH,)), ('go', (w.ACTIVITY,)), ('game', ('launch', w.game('steam-1'))),
            ('section', ('deals',)), ('go', (w.DEALS,)),
            ('run', (['--proton-install', 'GE-Proton10-25'], "Installing GE-Proton10-25", None,
                     'install-proton')),
            ('reveal', ('gamma',)), ('go', (w.HEALTH,)), ('fitgirl', ()),
            ('go', (w.DOWNLOADS,))])
        job = nx.Job(['nexus-cli', 'x'], 'Hollow', 'hk', 'install')
        w.jobs.jobs.append(job)
        self.addCleanup(lambda: job in w.jobs.jobs and w.jobs.jobs.remove(job))
        with mock.patch.object(w, '_open_job', rec('job')):
            w.moment_action(next(m for m in fy.moments if m['kind'] == 'running'))
        self.assertEqual(calls[-1], ('job', (job,)))

    @linux_features
    def test_no_ge_moment_without_proton(self):
        from nexus import features
        w, fy = self._fyn(inputs=dict(fyn_inputs(self.win._games), proton=GE))
        self.assertIn('install_ge', [m['action']['id'] for m in fy.moments])
        with mock.patch.object(features, 'FEATURES', frozenset()):
            fy.model.refresh()
            self.assertNotIn('install_ge', [m['action']['id'] for m in fy.moments])

    # ---- the Strip ----
    def test_strip_falls_back_on_banner_and_a_hidden_stage(self):
        w, fy = self._fyn(stage={'size': 'banner'})
        d = w.dashboard
        self.assertTrue(fy.pill.isHidden())
        self.assertTrue(fy.isVisibleTo(d))
        placed = {k: (r, c, s) for k, r, c, s in nx.dash_pack(d.items, d._cols, d._skipped)}
        self.assertEqual(placed['foryou'], (1, 0, d._cols))         # right after the stage
        items = [i for i in fy.findChildren(nx.StripItem) if not i.isHidden()]
        self.assertEqual(len(items), strip_count(fy.width()))
        more = next(b for b in fy.findChildren(QPushButton) if b.text().endswith(" more"))
        self.assertEqual(more.text(), f"{7 - len(items)} more")
        more.click()
        self._flush()
        self.assertEqual(len(fy.findChildren(nx.MomentRow)), 7)
        less = next(b for b in fy.findChildren(QPushButton) if b.text() == "Show less")
        less.click()
        self._flush()
        self.assertEqual(fy.findChildren(nx.MomentRow), [])
        self.assertEqual(len([i for i in fy.findChildren(nx.StripItem) if not i.isHidden()]),
                         len(items))
        next(i for i in w.prefs.dashboard if i['id'] == 'stage').update(size='cinematic',
                                                                         hidden=True)
        d.refresh()
        self.assertTrue(fy.isVisibleTo(d))                       # no Stage: the Strip
        self.assertTrue(fy.pill.isHidden())

    def test_strip_style_and_its_states(self):
        w, fy = self._fyn(style='strip')
        d = w.dashboard
        self.assertTrue(fy.isVisibleTo(d))
        self.assertTrue(fy.pill.isHidden())
        self.assertGreaterEqual(fy.minimumHeight(), 0)
        self._inputs = {}
        d.refresh(['foryou'])
        self.assertFalse(fy.isVisibleTo(d))                       # nothing: out of the layout
        self._inputs = ONE_FRIEND
        d.refresh(['foryou'])
        self.assertTrue(fy.isVisibleTo(d))
        self._flush()
        items = [i for i in fy.findChildren(nx.StripItem) if not i.isHidden()]
        self.assertEqual(len(items), 1)
        self.assertLessEqual(items[0].maximumWidth(), scaled(480))
        self.assertEqual(len([b for b in items[0].findChildren(QWidget)
                              if b.toolTip() == "Not now"]), 1)

    # ---- Customise ----
    def test_customise_placeholder_style_and_kinds(self):
        w, fy = self._fyn()
        d = w.dashboard
        d.set_editing(True)
        QApplication.processEvents()
        self.assertTrue(fy.isVisibleTo(d))                       # findable in Customise
        notes = [lab.text() for lab in fy.findChildren(QLabel) if lab.objectName() == "FynNote"]
        self.assertIn("Shown on the Stage, beside Play", notes)
        m = _more(self.win, 'foryou')
        self.assertTrue(m["On stage"].isChecked())
        self.assertNotIn("Strip", _more(self.win, 'news'))
        m = _more(self.win, 'foryou')
        m["Strip"].click()
        self.assertEqual(next(i for i in w.prefs.dashboard if i['id'] == 'foryou')['style'],
                         'strip')
        self.assertTrue([i for i in fy.findChildren(nx.StripItem) if not i.isHidden()])
        m["On stage"].click()
        self.assertEqual(next(i for i in w.prefs.dashboard if i['id'] == 'foryou')['style'], 'stage')
        fy.btn_kinds.setChecked(True)
        chips = {b.text(): b for b in fy.findChildren(QPushButton) if b.objectName() == "Chip"}
        self.assertEqual(list(chips), ["Downloads", "Friends playing", "Deals", "Updates",
                                       "Achievements", "Pick up again", "Storage"])
        self.assertTrue(all(b.isChecked() for b in chips.values()))
        self.assertIn("always show", chips['Storage'].toolTip())
        chips['Deals'].setChecked(False)
        chips = {b.text(): b for b in fy.findChildren(QPushButton) if b.objectName() == "Chip"}
        self.assertEqual(w.prefs.kinds_off, ['store'])
        self.assertNotIn('store', [m['kind'] for m in fy.moments])
        chips['Storage'].setChecked(False)
        self.assertIn('broken', [m['kind'] for m in fy.moments])  # a problem still shows
        d.set_editing(False)
        self.assertFalse(fy.isVisibleTo(d))                      # on the Stage again

    def test_kinds_chip_keeps_focus_when_the_strip_rebuilds(self):
        w, fy = self._fyn(style='strip')
        w.dashboard.set_editing(True)
        fy.btn_kinds.setChecked(True)
        QApplication.processEvents()
        chip = next(b for b in fy.findChildren(QPushButton) if b.text() == "Deals")
        self._focus(chip)
        chip.click()                                              # the moments change
        self._flush()
        self.assertEqual(w.prefs.kinds_off, ['store'])
        f = QApplication.focusWidget()
        self.assertEqual((f.objectName(), f.text(), f.isChecked()), ("Chip", "Deals", False))

    def test_dont_show_from_the_menu(self):
        w, fy = self._fyn()
        m = next(m for m in fy.moments if m['kind'] == 'store')
        self.assertEqual(fy.kind_name(m), "Deals")
        self.assertIsNone(fy.kind_name(fy.moments[0]))           # broken: no switch
        fy.dont_show('store')
        self.assertEqual(w.prefs.kinds_off, ['store'])
        self.assertNotIn('store', [x['kind'] for x in fy.moments])

    @staticmethod
    def _settle(w, passes=10):
        """Until Home's width stops changing: a one-column relayout takes
        Windows a few more event passes than Linux (wider fonts)."""
        last = None
        for _ in range(passes):
            QApplication.processEvents()
            now = (w.dashboard.width(), w.dashboard.stage.art.width())
            if now == last:
                return
            last = now

    def test_one_column_pill_line_and_cover_list(self):
        w, fy = self._fyn()
        # One column, whatever the platform's frame and scroll bar leave of the
        # window's 720 px minimum (Windows kept just over 700: two columns).
        p = mock.patch('nexus.gui.dashboard.dash_cols', lambda width: 1)
        p.start()
        self.addCleanup(p.stop)
        w.resize(720, 850)
        w.dashboard.relayout()
        self._settle(w)
        d, art = w.dashboard, w.dashboard.stage.art
        self.assertEqual(d._cols, 1)
        self.assertGreaterEqual(fy.line.indexOf(fy.pill), 0)      # its own line under Play
        self.assertLess(art.actions.indexOf(fy.pill), 0)
        fy.open_list()
        self._settle(w)
        lst = fy.list
        self.assertEqual(lst.property('cover'), True)
        m = art.layout().contentsMargins()
        self.assertEqual(lst.width(), art.width() - m.left() - m.right())
        self.assertGreaterEqual(lst.y(), SP['3'])
        w.resize(1000, 850)                     # resized while open: the list follows the art
        self._settle(w)
        m = art.layout().contentsMargins()
        self.assertEqual(lst.width(), art.width() - m.left() - m.right())
        fy.close_list()
        p.stop()
        w.resize(1300, 850)
        QApplication.processEvents()
        QApplication.processEvents()
        self.assertGreaterEqual(art.actions.indexOf(fy.pill), 0)


@unittest.skipIf(nx is None, "PyQt6 not available")
class HomeColumns(unittest.TestCase):
    """w-101: Home froze for good after a click. The Dashboard chose its
    columns from its own width, but that width is the scroll area's
    viewport or the Dashboard's own minimum, whichever is wider, and both
    the minimum and (through the content height) the vertical scroll bar
    follow the column count. Near a breakpoint one column made it wide
    enough for two and two narrow enough for one, forever, on the UI
    thread. Each test gives the Stage a size that depends on the column
    count, as the fuzz recorded (707 px wide in one column at a 698 px
    viewport), and asserts the columns settle. A runaway is cut off after
    CAP relayouts so a regression fails instead of hanging the suite."""
    setUpClass = Window.__dict__['setUpClass']
    tearDownClass = Window.__dict__['tearDownClass']
    setUp = Window.setUp
    tearDown = Window.tearDown
    CAP = 40

    def _home(self):
        w = self.win
        w.prefs.dashboard = nx.dash_default()
        w.go(w.HOME)
        w.dashboard.refresh()
        QApplication.processEvents()
        return w, w.dashboard

    def _count(self, dash):
        """Count column changes; past CAP, relayout stops doing anything."""
        D = type(dash)
        real = D.relayout
        seen = {'changes': 0, 'calls': 0}

        def relayout(this, force=False):
            seen['calls'] += 1
            if seen['calls'] > self.CAP:
                return
            before = this._cols
            real(this, force)
            if this._cols != before:
                seen['changes'] += 1
        p = mock.patch.object(D, 'relayout', relayout)
        p.start()
        self.addCleanup(p.stop)
        return seen

    def _stage_follows_cols(self, dash, width=None, height=None):
        """The Stage's minimum follows the column count `relayout` just set."""
        stage = dash.stage
        real = type(stage).set_editing

        def set_editing(this, on, size, shelf=None):
            real(this, on, size, shelf)
            if this is stage:
                if width:
                    this.setMinimumWidth(width.get(dash._cols, 0))
                if height:
                    this.setMinimumHeight(height.get(dash._cols, 0))
        p = mock.patch.object(type(stage), 'set_editing', set_editing)
        p.start()
        self.addCleanup(p.stop)

    def _resize_to(self, dash, target):
        """Window width that gives the Dashboard `target` px (as it is now)."""
        w = self.win
        w.resize(w.width() + target - dash.width(), w.height())
        QApplication.processEvents()

    def test_a_minimum_wider_than_the_breakpoint_settles(self):
        w, dash = self._home()
        self._resize_to(dash, 900)
        self.assertEqual(dash._cols, 2)
        self._stage_follows_cols(dash, width={1: 707})
        dash.relayout(force=True)
        QApplication.processEvents()
        seen = self._count(dash)
        w.resize(w.width() - (dash.width() - 698), w.height())
        for _ in range(3):
            QApplication.processEvents()
        self.assertLessEqual(seen['calls'], 3, seen)
        self.assertLessEqual(seen['changes'], 1, seen)

    def test_the_scroll_bar_coming_and_going_settles(self):
        """Two columns taller than the viewport, one shorter: the bar comes
        with two and takes the width two needed."""
        w, dash = self._home()
        view = w.homeview
        w.resize(w.width(), 1600)                 # one column fits without the bar
        self._resize_to(dash, 900)
        self._stage_follows_cols(dash, height={2: 4000, 3: 4000})
        dash.relayout(force=True)
        for _ in range(3):
            QApplication.processEvents()
        bar = view.verticalScrollBar()
        self.assertTrue(bar.isVisible())
        seen = self._count(dash)
        # Just wide enough for two without the bar, too narrow with it.
        sb = bar.width()
        self.assertGreater(sb, 0)
        no_bar = dash.width() + sb
        w.resize(w.width() + (700 + sb // 2) - no_bar, w.height())
        for _ in range(10):                       # one flip per pass: a busy loop
            QApplication.processEvents()
        self.assertLessEqual(seen['calls'], 3, seen)
        self.assertLessEqual(seen['changes'], 1, seen)

    def test_a_restyle_or_scale_change_checks_the_columns_again(self):
        """Size (Appearance) changes the bar and margins without resizing
        the view: a restyle alone, and set_appearance, re-run the choice."""
        w, dash = self._home()
        self._resize_to(dash, 900)
        self.assertEqual(dash._cols, 2)
        D = type(dash)
        with mock.patch.object(D, 'avail_width', return_value=600):
            QApplication.instance().setStyleSheet(nx.build_stylesheet())
            for _ in range(3):
                QApplication.processEvents()
            self.assertEqual(dash._cols, 1)
        before = dict(w.prefs.appearance)
        try:
            with mock.patch.object(D, 'avail_width', return_value=1200):
                w.set_appearance(dict(before, scale=1.25), save=False)
                for _ in range(3):
                    QApplication.processEvents()
                self.assertEqual(dash._cols, 3)
        finally:
            w.set_appearance(before, save=False)

    def test_packed_grid_settles_at_both_breakpoints(self):
        """w-154: the Packed grid's height follows the columns, and so does
        the scroll bar: sweeping across each breakpoint still changes the
        columns at most once per crossing."""
        w, dash = self._home()
        seen = self._count(dash)
        for sweep in ((1101, 1099, 1102, 1098), (701, 699, 702, 698)):
            self._resize_to(dash, sweep[0] + 200)
            for target in sweep:
                before = dict(seen)
                self._resize_to(dash, target)
                for _ in range(3):
                    QApplication.processEvents()
                self.assertLessEqual(seen['changes'] - before['changes'], 1, (target, seen))
                self.assertLessEqual(seen['calls'] - before['calls'], 3, (target, seen))
                cols = dash._cols
                QApplication.processEvents()
                self.assertEqual(dash._cols, cols, target)           # settled
        self.assertLess(seen['calls'], self.CAP)

    def test_columns_follow_the_window_as_before(self):
        """Normal widths still give 1, 2 and 3 columns."""
        w, dash = self._home()
        for target, cols in ((1200, 3), (900, 2), (600, 1)):
            self._resize_to(dash, target)
            self.assertEqual(dash._cols, cols, (target, dash.width()))


class HomeGrid(unittest.TestCase):
    """w-143: a Tall widget covers two grid rows, and a card narrower than
    the grid keeps its own height at the top of its row instead of
    stretching to a taller neighbour. Run in Customise so empty widgets
    still take part in the layout."""
    setUpClass = Window.__dict__['setUpClass']
    tearDownClass = Window.__dict__['tearDownClass']
    setUp = Window.setUp
    tearDown = Window.tearDown

    def _home(self, *sizes):
        """Home at 3 columns with (id, size) pairs first, the rest hidden."""
        w = self.win
        picked = dict(sizes)
        order = [k for k, _ in sizes]
        items = [{'id': k, 'size': picked.get(k, s), 'hidden': k not in picked}
                 for k, _sizes, s, _h in nx.DASH_KINDS]
        items.sort(key=lambda i: order.index(i['id']) if i['id'] in order else 99)
        w.prefs.dashboard = items
        # These layouts are about a System card with its tiles (~183 px); all
        # fine would make it one line (w-165), so something needs you here.
        w.health.checks = [{'status': 'fail', 'title': 'Something is off'}]
        w.go(w.HOME)
        w.resize(1300 + nx.scaled(328), 900)             # Home's 1300 px, beside the panel
        w.dashboard.set_editing(True)
        w.dashboard.refresh()
        # The window's 250 ms debounced dashboard refresh (dash_update) is pending after
        # setUp: on a slow machine it fires in the middle of a test and adds relayouts
        # (flow passes) to whatever it counts. Run it now, on our terms.
        w._dash_timer.stop()
        w._flush_dashboard()
        for _ in range(6):
            QApplication.processEvents()
        return w, w.dashboard

    def _geo(self, dash, k):
        """A widget's box in grid coordinates (px from the grid's top)."""
        g, top = dash.widgets[k].geometry(), dash.grid.geometry().y()
        return g.x(), g.y() - top, g.width(), g.height()

    def test_tall_news_is_one_column(self):
        w, dash = self._home(('news', 'tall'), ('save', 'small'), ('pick', 'small'),
                             ('week', 'small'))
        self.assertEqual(dash._cols, 3)
        news = {p.id: p for p in dash.placed}['news']
        self.assertEqual(news.span, 1)                  # no second row to cover (w-154)
        self.assertLess(dash.widgets['news'].width(), dash.width() // 2)

    def test_small_card_beside_a_wide_ends_on_the_run_line(self):
        w, dash = self._home(('system', 'wide'), ('news', 'small'), ('deals', 'wide'))
        for k in ('system', 'news', 'deals'):
            self.assertTrue(dash.widgets[k].isVisible(), k)
        for it in (dash.grid.itemAt(i) for i in range(dash.grid.count())):
            self.assertFalse(it.alignment())            # alignment would stop it growing
        bottoms = {k: (lambda g: g[1] + g[3])(self._geo(dash, k))
                   for k in ('system', 'news', 'deals')}
        self.assertLess(bottoms['system'], bottoms['deals'])           # deals sits under it
        self.assertAlmostEqual(bottoms['news'], bottoms['deals'], delta=1)   # the run's line
        news = dash.widgets['news']
        self.assertGreaterEqual(news.height(), news.layout().totalHeightForWidth(news.width()))

    def test_geometry_equals_placed(self):
        w, dash = self._home(('system', 'wide'), ('news', 'tall'), ('save', 'small'),
                             ('pick', 'small'), ('deals', 'wide'), ('week', 'small'))
        dash.layout().activate()
        self.assertTrue(dash.placed)
        hg = nx.DASH_DENSITY[dash.density]['grid_h']
        colw = (dash.grid.geometry().width() - 2 * hg) / 3
        for p in dash.placed:
            x, y, wd, h = self._geo(dash, p.id)
            self.assertAlmostEqual(y, p.y, delta=1, msg=p)
            self.assertAlmostEqual(h, p.h, delta=1, msg=p)
            self.assertAlmostEqual(x, p.col * (colw + hg),
                                   delta=1, msg=p)
            self.assertAlmostEqual(wd, p.span * colw + (p.span - 1) * hg,
                                   delta=1, msg=p)

    def test_wide_stage_neighbour_fills_to_the_continue_row(self):
        w, dash = self._home(('stage', 'wide'), ('save', 'small'))
        self.assertEqual(dash._cols, 3)
        dash.layout().activate()
        stage, save = self._geo(dash, 'stage'), self._geo(dash, 'save')
        self.assertEqual(save[1], stage[1])                          # side by side
        self.assertAlmostEqual(save[1] + save[3], stage[1] + stage[3], delta=1)

    def test_customise_keeps_three_columns_at_1440(self):
        """Customise at 1440 px stays three columns with the panel docked (w-157)."""
        w, dash = self._home(('news', 'small'), ('save', 'small'), ('pick', 'small'))
        w.resize(1440, 900)
        for _ in range(4):
            QApplication.processEvents()
        self.assertTrue(dash.editing)
        self.assertEqual(dash._cols, 3)
        self.assertTrue(dash.panel.isVisible())
        self.assertEqual(dash.cols_width(), dash.avail_width() + nx.scaled(328))
        dash.panel.fold(True)                                       # the rail: still three
        for _ in range(4):
            QApplication.processEvents()
        self.assertEqual((dash._cols, dash.cols_width()),
                         (3, dash.avail_width() + nx.scaled(56)))

    # ---- the on-card bar and its More menu (w-159) ----
    def _bars(self, dash):
        return [k for k, w in dash.widgets.items() if w.editbar.isVisibleTo(dash)]

    def test_selecting_a_card_shows_only_its_bar(self):
        w, dash = self._home(('news', 'small'), ('save', 'small'), ('pick', 'small'))
        self.assertEqual(self._bars(dash), [])                       # Customise alone: no bars
        dash.select('news')
        for _ in range(3):
            QApplication.processEvents()
        self.assertEqual(self._bars(dash), ['news'])
        bar = dash.widgets['news']
        self.assertTrue(bar.btn_more.isVisibleTo(bar))
        self.assertFalse(dash.more_menu.isVisible())                 # options open on More, not on select
        dash.select('pick')
        self.assertEqual(self._bars(dash), ['pick'])
        dash.set_editing(False)
        self.assertEqual(self._bars(dash), [])
        self.assertIsNone(dash.selected)

    def test_focus_in_a_card_selects_it(self):
        w, dash = self._home(('news', 'small'), ('save', 'small'), ('pick', 'small'))
        dash.widgets['pick'].btn.setFocus(Qt.FocusReason.TabFocusReason)
        for _ in range(3):
            QApplication.processEvents()
        if QApplication.focusWidget() is not dash.widgets['pick'].btn:
            self.skipTest("offscreen gave no focus")
        self.assertEqual(dash.selected, 'pick')

    def test_more_menu_style_size_hide_and_undo(self):
        w, dash = self._home(('stage', 'cinematic'), ('week', 'small'), ('pick', 'small'))
        dash.select('week')
        week = dash.widgets['week']
        week.btn_more.click()
        menu = dash.more_menu
        self.assertTrue(menu.isVisible())
        self.assertIs(w.nav_scope(), menu.card)                      # arrows stay inside it
        radios = {r.text(): r for r in menu.card.findChildren(QRadioButton)}
        self.assertEqual(sorted(radios), ["Bars", "Number only", "Small", "Wide"])
        self.assertTrue(radios["Bars"].isChecked())
        self.assertTrue(any(b.text() == "Hide this widget" for b in menu.card.findChildren(QPushButton)))
        radios["Number only"].click()
        item = next(i for i in dash.items if i['id'] == 'week')
        self.assertEqual(item['style'], 'number')
        self.assertTrue(dash.panel.btn_undo.isEnabled())
        dash.undo()
        self.assertNotEqual(next(i for i in dash.items if i['id'] == 'week').get('style'), 'number')
        hide = next(b for b in menu.card.findChildren(QPushButton) if b.text() == "Hide this widget")
        hide.click()
        self.assertTrue(next(i for i in dash.items if i['id'] == 'week')['hidden'])
        self.assertFalse(menu.isVisible())
        dash.undo()
        self.assertFalse(next(i for i in dash.items if i['id'] == 'week')['hidden'])

    def test_more_menu_size_radios_follow_the_spec(self):
        w, dash = self._home(('stage', 'cinematic'), ('week', 'small'))
        dash.select('stage')
        dash.widgets['stage'].btn_more.click()
        radios = {r.text(): r for r in dash.more_menu.card.findChildren(QRadioButton)}
        for t in ("Cinematic", "Wide", "Banner", "Row on art", "Clean"):
            self.assertIn(t, radios)
        radios["Banner"].click()
        self.assertEqual(next(i for i in dash.items if i['id'] == 'stage')['size'], 'banner')
        dash.undo()
        self.assertEqual(next(i for i in dash.items if i['id'] == 'stage')['size'], 'cinematic')

    def test_more_menu_focus_inside_and_escape_closes(self):
        w, dash = self._home(('news', 'small'), ('pick', 'small'))
        dash.select('pick')
        more = dash.widgets['pick'].btn_more
        more.setFocus()
        more.click()
        menu = dash.more_menu
        f = QApplication.focusWidget()
        if f is None:
            self.skipTest("offscreen gave no focus")
        self.assertTrue(menu.card.isAncestorOf(f))
        QTest.keyClick(f, Qt.Key.Key_Escape)
        self.assertFalse(menu.isVisible())
        self.assertIs(w.nav_scope(), w)
        self.assertIs(QApplication.focusWidget(), more)

    def test_pick_vibe_chip_is_undoable_and_stays_on_the_card(self):
        w, dash = self._home(('news', 'small'), ('pick', 'small'))
        pick = dash.widgets['pick']
        dash.select('pick')
        self.assertFalse(dash.widgets['pick'].editbar.isAncestorOf(pick.chips))
        pick._choose('coop')
        self.assertTrue(dash.panel.btn_undo.isEnabled())

    def test_bar_keeps_three_columns_at_1440(self):
        w, dash = self._home(('stage', 'cinematic'), ('news', 'small'), ('save', 'small'), ('pick', 'small'))
        w.resize(1440, 900)
        for k in ('stage', 'news', 'pick'):
            dash.select(k)
            for _ in range(4):
                QApplication.processEvents()
            self.assertEqual(dash._cols, 3, k)

    def test_docked_home_never_scrolls_sideways(self):
        """w-157: with the panel (or the rail) docked, the grid never needs
        more than the scroll area gives it (the horizontal bar is off, so
        anything wider would be cut off): the column count follows the room."""
        w, dash = self._home(('stage', 'cinematic'), ('week', 'small'), ('pick', 'small'),
                             ('friends', 'small'), ('system', 'wide'))
        want = {(1440, False): 3, (1440, True): 3, (1300, False): 2, (1300, True): 3,
                (1180, False): 2, (1180, True): 3, (1100, False): 2, (1100, True): 2}
        for (width, fold), cols in want.items():
            w.resize(width, 900)
            dash.panel.fold(fold)
            for _ in range(5):
                QApplication.processEvents()
            view = w.homeview
            vp = view.viewport().width()
            self.assertEqual(dash._cols, cols, (width, fold))
            self.assertLessEqual(view.widget().width(), vp, (width, fold, dash._cols))
            self.assertFalse(view.horizontalScrollBar().isVisible(), (width, fold))
        dash.panel.fold(False)

    # ---- the four layouts the exploration measured (w-154) ----
    STATS_MIX = [('heatmap', 'full'), ('news', 'tall'), ('onthisday', 'small'),
                 ('backlog', 'wide'), ('spacemap', 'wide'), ('milestones', 'small'),
                 ('pick', 'small'), ('week', 'small'), ('system', None)]
    CINEMATIC_PLUS = ['save', 'system', 'news', 'deals', 'heatmap',
                      'onthisday', 'backlog', 'milestones', 'spacemap']

    def _layouts(self):
        """name -> (items, density), as the exploration's four layouts."""
        from nexus.gui.layouts import dash_preset, PRESET_DENSITY
        dflt = nx.DASH_DEFAULT_SIZE

        def shown(base, extra):
            items = [dict(i) for i in base]
            order = [k for k, _s in extra]
            for k, size in extra:
                it = next(i for i in items if i['id'] == k)
                it['hidden'], it['size'] = False, size or dflt[k]
            first = [i for i in items if i['id'] in order]
            first.sort(key=lambda i: order.index(i['id']))
            return first + [i for i in items if i['id'] not in order]
        cin = [i for i in dash_preset('cinematic')]
        cin_shown = [i['id'] for i in cin if not i['hidden']]
        plus = shown(cin, [(k, next((i['size'] for i in cin if i['id'] == k and not i['hidden']),
                                    None)) for k in cin_shown]
                     + [(k, None) for k in self.CINEMATIC_PLUS if k not in cin_shown])
        base = dash_preset('stats')
        for i in base:
            i['hidden'] = True
        mix = shown(base, self.STATS_MIX)
        next(i for i in mix if i['id'] == 'pick')['style'] = 'wheel'
        return {'Stats': (dash_preset('stats'), PRESET_DENSITY['stats']),
                'Dashboard': (dash_preset('dashboard'), PRESET_DENSITY['dashboard']),
                'Stats mix': (mix, 'compact'),
                'Cinematic+': (plus, 'comfortable')}

    def _measured(self, dash):
        """What the cards really occupy: grid_flow.Placed from their geometry."""
        from nexus.gui import grid_flow
        hg, vg = (nx.DASH_DENSITY[dash.density][k] for k in ('grid_h', 'grid_v'))
        cols, g0 = dash._cols, dash.grid.geometry()
        colw = (g0.width() - (cols - 1) * hg) / cols
        real = []
        for p in dash.placed:
            g = dash.widgets[p.id].geometry()
            real.append(grid_flow.Placed(
                p.id, round((g.x() - g0.x()) / (colw + hg)),
                round((g.width() + hg) / (colw + hg)), g.y() - g0.y(), g.height()))
        return real, cols, vg

    def _full_home(self, name):
        from tests.test_gui_insight_widgets import payload
        from tests.test_gui_stats_widgets import payload as stats_payload
        w, dash = self._home()
        w._on_library({'games': fake_games() + [
            {'slug': s, 'display_name': n, 'launcher': '/x'}
            for s, n in (('disco', 'Disco Elysium'), ('tunic', 'Tunic'), ('hades', 'Hades'),
                         ('gris', 'Gris'))],
            'disks': []}, '')
        dash.set_editing(False)
        items, density = self._layouts()[name]
        dash.apply_layout(items, density)
        stats = stats_payload()
        dash.feed.data = dict(payload(), **{k: stats[k] for k in ('backlog', 'space', 'space_more',
                                                                  'facts')})
        dash.refresh()
        w.resize(1440, 900)
        for _ in range(8):
            QApplication.processEvents()
        dash.layout().activate()
        return w, dash

    def test_four_layouts_under_4_percent(self):
        from nexus.gui import grid_flow
        shares, before = {}, dict(self.win.prefs.appearance)
        self.win.set_appearance(dict(before, theme='forest'), save=False)
        try:
            for name in self._layouts():
                with self.subTest(layout=name):
                    w, dash = self._full_home(name)
                    self.assertEqual(dash._cols, 3)
                    real, cols, vg = self._measured(dash)
                    self.assertTrue(real)
                    shares[name] = grid_flow.empty_share(real, cols, vg)
                    self.assertLess(shares[name], 0.04, (name, shares[name], real))
        finally:
            self.win.set_appearance(before, save=False)
        self.assertEqual(set(shares), set(self._layouts()))

    def test_relayout_under_100ms(self):
        """Every kind shown, Customise on: a relayout plus its layout pass
        stays well under a tenth of a second."""
        import time
        w, dash = self._home()
        dash.apply_layout([dict(i, hidden=False) for i in dash.items])
        w.resize(1440, 900)
        for _ in range(6):
            QApplication.processEvents()
        best = 1e9
        for _ in range(3):
            t0 = time.perf_counter()
            dash.relayout(force=True)
            dash.layout().activate()
            dash.grid.heightForWidth(dash.grid.geometry().width())    # measured, shown or not
            best = min(best, time.perf_counter() - t0)
        self.assertGreater(len(dash.placed), 10)
        self.assertLess(best, 0.1, best)

    def test_tall_news_fills(self):
        w, dash = self._home(('news', 'tall'), ('system', 'wide'))
        news = dash.widgets['news']
        dash.hub.newspage.data = {'items': [
            {'title': f"Story {i}", 'source': "Src", 'url': f"https://x/{i}", 'ts': 0}
            for i in range(8)]}
        dash.refresh(['news'])                   # six rows at Tall, no KeyError
        for _ in range(4):
            QApplication.processEvents()
        self.assertTrue(news.isVisible())
        self.assertGreaterEqual(news.height(), news.layout().totalHeightForWidth(news.width()))

    def _news_passes(self, grows):
        """News (12 stories) fills in a run: the card, how often the grid placed
        cards meanwhile, and how often once it had settled."""
        from nexus.gui import widgets as WG
        w, dash = self._home(('system', 'wide'), ('news', 'small'), ('deals', 'wide'))
        dash.select('system')                  # its bar makes the run taller than News's rows
        news = dash.widgets['news']
        dash.hub.newspage.data = {'items': [
            {'title': f"Story {i}", 'source': "Src", 'url': f"https://x/{i}", 'ts': 0}
            for i in range(12)]}
        calls = []
        real = WG.flow

        def spy(*a, **k):
            # Only this Home's grid: a window an earlier test left behind relayouts on
            # its own timers, in the same process, and would count here (a flake).
            if sys._getframe(1).f_locals.get('self') is dash.grid:
                calls.append(1)
            return real(*a, **k)
        with mock.patch.object(WG, 'flow', spy), \
                mock.patch.object(type(news), 'grows', property(lambda self: grows)):
            dash.refresh(['news'])
            for _ in range(8):
                QApplication.processEvents()
            filled = len(calls)
            if news.more is not None:
                news.more.fit()                              # a refit at the same height
            dash.layout().activate()
            for _ in range(4):
                QApplication.processEvents()
        return news, filled, len(calls) - filled

    def test_grown_card_shows_more_rows_and_asks_for_no_second_relayout(self):
        """w-155: News beside a wide card ends on the run's line; with 12
        stories it shows more than its natural rows there. The grid measures
        and places a growing card as it does a plain one (the one extra step
        is the spacing the extra rows' host adds), and once it has settled,
        nothing asks it to place again."""
        _control, base, _after = self._news_passes(False)
        news, filled, after = self._news_passes(True)
        self.assertIsNotNone(news.more)
        self.assertGreater(news.more.shown, 0)
        self.assertTrue(news.more.isVisible())
        self.assertGreater(news.height(), news.layout().totalHeightForWidth(news.width()))
        self.assertLessEqual(filled, base + 2)
        self.assertEqual(after, 0)

    def test_pad_move_down_keeps_focus_on_the_arrow(self):
        w, dash = self._home(('save', 'small'), ('news', 'tall'), ('pick', 'small'),
                             ('deals', 'small'), ('week', 'small'), ('system', 'wide'))
        w.show()
        dash._edit('news', 'down')
        for _ in range(4):
            QApplication.processEvents()
        ids = [i['id'] for i in dash.items if not i['hidden']]
        self.assertEqual(ids.index('news'), ids.index('week') + 1)       # the card under it in its column
        f = QApplication.focusWidget()
        self.assertIsNotNone(f)
        self.assertTrue(dash.widgets['news'].isAncestorOf(f))
        self.assertTrue(f.toolTip().lower().endswith('down'))

    # ---- w-156: moves by column, the Stage's column, Tall as a minimum ----
    def _col_of(self, dash, k):
        return {p.id: p for p in dash.placed}[k]

    def test_move_up_lands_over_the_card_you_see(self):
        w, dash = self._home(('save', 'small'), ('pick', 'small'), ('week', 'small'),
                             ('system', 'small'), ('news', 'small'), ('deals', 'small'))
        dash.layout().activate()
        me = self._col_of(dash, 'news')
        above = [p for p in dash.placed if p.id != 'news' and p.col == me.col and p.y < me.y]
        self.assertTrue(above)
        want = max(above, key=lambda p: p.y).id
        dash._edit('news', 'up')
        for _ in range(4):
            QApplication.processEvents()
        ids = [i['id'] for i in dash.items if not i['hidden']]
        self.assertEqual(ids.index('news'), ids.index(want) - 1)

    def test_wishlist_card_is_as_tall_as_what_it_shows(self):
        """w-163: the tiles' minimum height (two columns, many rows) must not
        stretch the card: at Wide it is its content plus padding, and Your
        week beside it ends on the same line."""
        w = self.win
        w._dash_timer.stop()
        w.config['gamedb_enabled'] = True
        wish = [{'appid': i, 'title': f"Game {i}", 'headerImage': None,
                 'price': {'onSale': True, 'cutPct': 10 + i, 'currentStr': '€5'}}
                for i in range(1, 13)]
        w.dealspage.res = {'configured': True, 'url': 'https://gdb.example',
                           'summary': {'wishlist': wish, 'upcoming': []}}
        w.dealspage._loaded = True
        w, dash = self._home(('deals', 'wide'), ('week', 'small'))
        w._dash_timer.stop()
        w._flush_dashboard()
        for _ in range(4):
            QApplication.processEvents()
        dash.layout().activate()
        card = dash.widgets['deals']
        self.assertEqual(card.size_, 'wide')
        self.assertTrue(card.tiles.isVisibleTo(card))
        shown = [c for c in card.findChildren(QWidget) if c.isVisibleTo(card) and c.height() > 0]
        bottom = max(c.mapTo(card, c.rect().bottomLeft()).y() + 1 for c in shown)
        self.assertLessEqual(card.height() - bottom, nx.SP['4'] + 4)

    def test_move_up_with_nothing_above_does_nothing(self):
        w, dash = self._home(('save', 'small'), ('pick', 'small'), ('week', 'small'))
        before = [i['id'] for i in dash.items]
        dash._edit('pick', 'up')
        self.assertEqual([i['id'] for i in dash.items], before)

    def test_tall_is_at_least_two_small_cards(self):
        w, dash = self._home(('news', 'tall'), ('save', 'small'), ('pick', 'small'),
                             ('week', 'small'), ('system', 'small'), ('deals', 'small'))
        dash.layout().activate()
        by = {p.id: p for p in dash.placed}
        nat = []
        for k in ('save', 'pick', 'week', 'system', 'deals'):
            wd = dash.widgets[k]
            nat.append(max(wd.heightForWidth(wd.width()), wd.layout().totalHeightForWidth(wd.width()),
                           wd.minimumSizeHint().height()))
        nat.sort()
        vg = nx.DASH_DENSITY[dash.density]['grid_v']
        if dash.widgets['news'].layout().totalHeightForWidth(dash.widgets['news'].width()) >= nat[len(nat) // 2]:
            self.assertGreaterEqual(by['news'].h, 2 * nat[len(nat) // 2] + vg)
        self.assertEqual(by['news'].span, 1)
        self.assertEqual(dash.widgets['news'].height(), by['news'].h)

    def test_stage_neighbours_end_on_the_continue_row(self):
        w, dash = self._home(('stage', 'wide'), ('save', 'small'), ('pick', 'small'),
                             ('week', 'small'), ('system', 'small'), ('deals', 'small'),
                             ('news', 'small'))
        dash.layout().activate()
        by = {p.id: p for p in dash.placed}
        st = by['stage']
        self.assertEqual(st.span, 2)
        beside = [p for p in dash.placed if p.id != 'stage' and p.col == 2 and p.y < st.y + st.h]
        self.assertTrue(beside)
        last = max(beside, key=lambda p: p.y)
        # The column reaches the Stage's bottom. With these cards it may go past it: System
        # (183 px) ends 6 px past the Stage, within tol, so it stays beside; Wishlist and News
        # (88 px each) then sit under the Stage and end the run 108 px lower, and evening
        # stretches System to that line (no placement avoids it, see test_grid_flow
        # BesideAWide.test_a_card_within_tol_is_stretched_to_the_run_line).
        self.assertGreaterEqual(last.y + last.h, st.y + st.h - 2)
        nat = dash.widgets['stage'].layout().totalHeightForWidth(dash.widgets['stage'].width())
        self.assertLessEqual(st.h, nat + 2)                   # the Stage itself is not stretched

    def test_spatial_nav_reaches_every_card_on_stats_and_dashboard(self):
        from nexus.gui.input import SpatialNav
        from PyQt6.QtCore import Qt as _Qt
        keys = (_Qt.Key.Key_Right, _Qt.Key.Key_Down, _Qt.Key.Key_Left, _Qt.Key.Key_Up)
        for name in ('Stats', 'Dashboard'):
            w, dash = self._full_home(name)
            w.show()
            nav = SpatialNav(w)
            cards = {k: wd for k, wd in dash.widgets.items() if wd.isVisible()}
            targets = {k: [f for f in wd.findChildren(QWidget)
                           if f.isVisible() and f.isEnabled()
                           and (f.focusPolicy() & _Qt.FocusPolicy.TabFocus)
                           and not f.size().isEmpty()] for k, wd in cards.items()}
            self.assertGreaterEqual(sum(1 for fs in targets.values() if fs), 6, name)
            start = next(f for fs in targets.values() for f in fs)
            seen, todo = {start}, [start]
            while todo:
                cur = todo.pop()
                for key in keys:
                    nxt = nav.move(cur, key)
                    if nxt is not None and nxt not in seen:
                        seen.add(nxt)
                        todo.append(nxt)
            for k, fs in targets.items():
                if fs:
                    self.assertTrue(any(f in seen for f in fs), f"{name}: {k} not reached")


class UpdateAll(unittest.TestCase):
    """Updates ready's "Update all (N)" (w-167): the repack updates queue one
    after another; busy and playing games are skipped; 2+ asks first."""
    setUpClass = Window.__dict__['setUpClass']
    tearDownClass = Window.__dict__['tearDownClass']
    setUp = Window.setUp
    tearDown = Window.tearDown

    def games(self):
        return [{'slug': 'a', 'display_name': 'A', 'repack_update': '/r/a', 'update_pending': True,
                 'installed': True, 'launcher': '/x/a'},
                {'slug': 'b', 'display_name': 'B', 'repack_update': '/r/b', 'update_pending': True,
                 'installed': True, 'launcher': '/x/b'},
                {'slug': 'c', 'display_name': 'C', 'repack_update': '/r/c', 'update_pending': True,
                 'installed': True, 'launcher': '/x/c', 'playing': True},
                {'slug': 'd', 'display_name': 'D', 'repack_update': '/r/d', 'update_pending': True,
                 'installed': True, 'launcher': '/x/d'},
                {'slug': 's', 'display_name': 'S', 'source': 'steam', 'update_pending': True,
                 'installed': True, 'launcher': '/x/s', 'appid': 5}]

    def widget(self, games):
        from nexus.gui import dashboard as D
        w = self.win
        w._games = games
        wd = D.UpdatesWidget()
        self.addCleanup(wd.deleteLater)
        wd.fill(w)
        return wd

    def buttons(self, wd):
        return [b.text() for b in wd.findChildren(QPushButton) if b.text().startswith("Update all")]

    def test_button_counts_repack_updates_only(self):
        self.assertEqual(self.buttons(self.widget(self.games())), ["Update all (3)"])   # c plays
        with mock.patch.object(self.win.jobs, 'busy', lambda slug: slug in ('a', 'b', 'd')):
            self.assertEqual(self.buttons(self.widget(self.games())), [])           # none left: no button
        steam_only = [g for g in self.games() if g['slug'] == 's']
        self.assertEqual(self.buttons(self.widget(steam_only)), [])
        self.assertEqual(self.buttons(self.widget([])), [])

    def test_update_all_queues_in_order_skipping_busy_and_playing(self):
        w = self.win
        w._games = self.games()
        started, asked = [], []
        with mock.patch.object(w, '_start_install',
                               lambda argv, name, slug, *a, **k: started.append((argv[-4:], slug))), \
                mock.patch.object(w.jobs, 'busy', lambda slug: slug == 'd'), \
                mock.patch.object(w, 'toast', lambda *a, **k: asked.append(('toast', a[0]))), \
                mock.patch.object(w, 'confirm',
                                  lambda title, text, yes, on_yes, danger=True:
                                  asked.append((title, text, yes, danger, on_yes))):
            w.update_all([g for g in w._games if g.get('repack_update')])
            self.assertEqual(started, [])                        # 2 left (a, b): asks first
            title, text, yes, danger, on_yes = asked[-1]
            self.assertEqual((title, yes, danger), ("Update 2 games?", "Update all", False))
            self.assertIn("one after another", text)
            on_yes()
        self.assertEqual([s for _a, s in started], ['a', 'b'])

    def test_one_game_does_not_ask(self):
        w = self.win
        w._games = self.games()
        started, asked = [], []
        with mock.patch.object(w, '_start_install',
                               lambda argv, name, slug, *a, **k: started.append(slug)), \
                mock.patch.object(w, 'confirm', lambda *a, **k: asked.append(a)):
            w.update_all([w._games[0]])
        self.assertEqual((started, asked), (['a'], []))

    def test_nothing_to_do_says_so(self):
        w = self.win
        w._games = self.games()
        toasts = []
        with mock.patch.object(w, '_start_install', lambda *a, **k: self.fail("installed")), \
                mock.patch.object(w, 'toast', lambda *a, **k: toasts.append(a[0])):
            w.update_all([w._games[2]])                          # the one that plays
        self.assertTrue(toasts)

    def test_the_button_asks_through_the_window(self):
        wd = self.widget(self.games())
        got = []
        with mock.patch.object(self.win, 'update_all', got.append):
            next(b for b in wd.findChildren(QPushButton) if b.text().startswith("Update all")).click()
        self.assertEqual([g['slug'] for g in got[0]], ['a', 'b', 'c', 'd'])

    def test_go_rechecks_after_the_confirm(self):
        w = self.win
        w._games = self.games()
        started, asked = [], []
        busy = set()
        with mock.patch.object(w, '_start_install',
                               lambda argv, name, slug, *a, **k: started.append(slug)), \
                mock.patch.object(w.jobs, 'busy', lambda slug: slug in busy), \
                mock.patch.object(w, 'toast', lambda *a, **k: asked.append(a[0])), \
                mock.patch.object(w, 'confirm', lambda t, x, y, on_yes, danger=True: asked.append(on_yes)):
            w.update_all([w._games[0], w._games[1], w._games[3]])
            on_yes = asked.pop()
            busy.add('b')                                    # b started something meanwhile
            w._games[3]['playing'] = True                    # d was launched
            on_yes()
        self.assertEqual(started, ['a'])
        self.assertTrue(any("busy or running" in str(x) for x in asked))

    def test_toast_words_follow_what_happened(self):
        w = self.win
        w._games = self.games()
        w._games[0].pop('repack_update')                     # a's update went away
        toasts = []
        with mock.patch.object(w, '_start_install', lambda *a, **k: self.fail("installed")), \
                mock.patch.object(w, 'toast', lambda *a, **k: toasts.append(a[0])):
            w.update_all([w._games[0]])
            w.update_all([w._games[2]])                      # c plays
        self.assertEqual(len(toasts), 2)
        self.assertIn("already up to date", toasts[0])
        self.assertIn("busy or running", toasts[1])

    def test_state_changes_refill_updates_once(self):
        w = self.win
        w._games = self.games()
        poked = []
        w._updates_ready = None
        with mock.patch.object(w, '_poke_home', lambda *e: poked.append(e)):
            w._mark_states()
            w._mark_states()                                 # same count: no second poke
            self.assertEqual(poked, [('updates',)])
            with mock.patch.object(w.jobs, 'busy', lambda slug: slug == 'a'):
                w._mark_states()
        self.assertEqual(poked, [('updates',), ('updates',)])


class HomeAsk(unittest.TestCase):
    """The install count ask on Home (w-102): from the 3rd start, while
    [stats] count is unset; answered once, never again."""
    setUpClass = Window.__dict__['setUpClass']
    tearDownClass = Window.__dict__['tearDownClass']
    setUp = Window.setUp
    tearDown = Window.tearDown

    def sync(self, **env):
        with mock.patch.dict(os.environ, {'DO_NOT_TRACK': '', 'NEXUS_NO_STATS': '',
                                          'NEXUS_NO_SETUP': '', **env}):
            self.win._sync_stats_ask()
        QApplication.processEvents()
        return not self.win.dashboard.ask.isHidden()

    def test_shows_once_then_never(self):
        w = self.win
        self.assertGreaterEqual(w.prefs.starts, 1)             # this start was counted
        self.assertTrue(w.dashboard.ask.isHidden())            # tests never see it on their own
        w.config = dict(w.config, stats_count=None, report_relay=True)
        w.prefs.setup_done = True              # else, with no library.json, it's a first run
        w.prefs.starts = 2
        self.assertFalse(self.sync())
        w.prefs.starts = 3
        self.assertTrue(self.sync())
        self.assertFalse(self.sync(DO_NOT_TRACK='1'))
        self.assertFalse(self.sync(NEXUS_NO_SETUP='1'))
        with mock.patch.object(nx.MainWindow, '_first_run', new_callable=mock.PropertyMock,
                               return_value=True):
            self.assertFalse(self.sync())                      # setup asks itself
        w.config['report_relay'] = False
        self.assertFalse(self.sync())
        w.config['report_relay'] = True
        self.assertTrue(self.sync())
        saved, pings = [], []
        answered = dict(w.config, stats_count=True)
        with patch_gui('save_config', saved.append), \
                patch_gui('load_config', lambda: dict(answered)), \
                patch_gui('cli_json', lambda args, cb, *a, **k: pings.append(args)):
            w.dashboard.ask.btn_yes.click()
        self.assertEqual(saved, [{('stats', 'count'): True}])
        self.assertEqual(pings, [['--stats-ping', '--json']])
        self.assertTrue(w.dashboard.ask.isHidden())
        self.assertIs(w.dashboard.ask.parent(), w.dashboard)  # hidden, not deleted
        w.prefs.starts = 50
        self.assertFalse(self.sync())                         # answered: never again
        w.config['stats_count'] = None
        self.assertTrue(self.sync())
        with patch_gui('save_config', saved.append), \
                patch_gui('load_config', lambda: dict(answered, stats_count=False)), \
                patch_gui('cli_json', lambda args, cb, *a, **k: pings.append(args)):
            w.dashboard.ask.btn_no.click()
        self.assertEqual(saved[-1], {('stats', 'count'): False})
        self.assertEqual(len(pings), 1)                       # "Don't" pings nothing
        self.assertFalse(self.sync())


@unittest.skipIf(nx is None, "PyQt6 not available")
class News(unittest.TestCase):
    def setUp(self):
        self._fetch = nx.ART.fetch
        self.fetched = []
        nx.ART.fetch = lambda url, cb: self.fetched.append(url)     # no network
        self.page = nx.NewsPage()
        self.page.resize(1200, 700)
        items = []
        for n in range(60):
            kind = ('feed', 'steam', 'proton')[n % 3]
            items.append({'kind': kind, 'source': {'feed': 'GOL', 'steam': 'Game',
                                                   'proton': 'GE-Proton'}[kind],
                          'title': f"Story {n}", 'link': f"https://e.com/{n}",
                          'date': f"2026-10-{8 - n // 20:02d}T10:00:00",
                          'summary': 'Words', 'appid': 7 if kind == 'steam' else None,
                          'image': f"https://img.e/{n}.webp" if kind == 'feed' and n else None})
        self.page.set_data({'items': items, 'sources': [], 'feeds': []})

    def tearDown(self):
        nx.ART.fetch = self._fetch
        self.page.deleteLater()
        QApplication.processEvents()

    def test_feature_grid_and_filters_reuse_cards(self):
        p = self.page
        # Story 0 has no picture; the lead is the newest one that does.
        self.assertEqual(p.feature.index, 3)
        self.assertEqual(len(p.tiles), p.PAGE)
        first = dict(p.tiles)
        p._pick('Proton')
        shown = [n for n, t in p.tiles.items() if t.isVisibleTo(p)]
        self.assertTrue(shown and all(p.items[n]['kind'] == 'proton' for n in shown))
        p._pick('all')
        for n, t in first.items():                       # the same cards, not rebuilt
            self.assertIs(p.tiles[n], t)
        self.assertTrue(p.btn_more.isVisibleTo(p))
        p._more()
        # 60 stories, one of them featured above the grid.
        self.assertEqual(sum(t.isVisibleTo(p) for t in p.tiles.values()), 59)
        self.assertFalse(p.btn_more.isVisibleTo(p))

    def test_manage_feeds_lists_every_source_and_batches_ticks(self):
        p = self.page
        feeds = [{'id': 'gol', 'name': 'GamingOnLinux', 'url': 'https://g/', 'user': False, 'on': True},
                 {'id': 'ign', 'name': 'IGN', 'url': 'https://i/', 'user': False, 'on': False},
                 {'id': 'user:https://m/', 'name': 'Mine', 'url': 'https://m/', 'user': True,
                  'on': True}]
        p.set_data({'items': [], 'sources': [], 'feeds': feeds,
                    'options': {'steam': True, 'proton': False}})
        boxes = [p.sources.itemAt(i).widget() for i in range(p.sources.count())]
        self.assertEqual([b.isChecked() for b in boxes], [True, False, True])
        self.assertEqual(boxes[2].text(), "Mine (yours)")
        self.assertEqual((p.opt_steam.isChecked(), p.opt_proton.isChecked()), (True, False))
        self.assertEqual(p.user_feeds.count(), 1)
        boxes[1].setChecked(True)
        boxes[0].setChecked(False)
        boxes[1].setChecked(False)               # the last tick on a source wins
        self.assertEqual(p._pending, {'ign': False, 'gol': False})
        sent = []
        patch = patch_gui('CliQuery', lambda args, cb: sent.append(args))
        patch.start()
        self.addCleanup(patch.stop)
        p._send_switches()
        self.assertEqual(sent, [['--news-source', 'ign', 'off', '--news-source', 'gol', 'off']])
        self.assertEqual(p._pending, {})

    def test_pictures_load_lazily(self):
        p = self.page
        p.show()
        for _ in range(3):           # 1st pass fits the cards to the width, then loads
            QApplication.processEvents()
            p._load_visible()
        widths = {t.W for t in p.tiles.values()}
        self.assertEqual(len(widths), 1)
        self.assertGreaterEqual(widths.pop(), p.MIN_W)
        asked = [n for n, t in p.tiles.items() if t.art.requested]
        self.assertTrue(asked)
        self.assertLess(len(asked), len(p.tiles))        # far-down cards wait
        self.assertTrue(all(u.startswith('https://img.e/') for u in self.fetched))

    def test_reader(self):
        p = self.page
        p.show()
        p.open_index(p._view[1])
        self.assertTrue(p.reader_open())
        self.assertEqual(p.reader.item['title'], p.items[p._view[1]]['title'])
        p.reader.step.emit(1)
        self.assertEqual(p._reading, p._view[2])
        p.close_reader()
        self.assertFalse(p.reader_open())
        p.open_item(p.items[10])
        self.assertEqual(p._reading, 10)

    def test_elide_lines(self):
        fm = QFontMetrics(QFont())
        out = nx.elide_lines("word " * 200, fm, 120, 3)
        self.assertEqual(len(out.split('\n')), 3)
        self.assertTrue(out.endswith('…'))
        self.assertEqual(nx.elide_lines("short", fm, 120, 3), "short")


if __name__ == '__main__':
    unittest.main()


class HomeLayouts(unittest.TestCase):
    """Customise Home's presets and saved layouts, Switch by time (w-92)."""
    tearDownClass = classmethod(Window.tearDownClass.__func__)
    setUp = Window.setUp
    tearDown = Window.tearDown

    @classmethod
    def setUpClass(cls):
        Window.setUpClass.__func__(cls)
        # No file, but the write-through a save does (prefs.write_through).
        nx.LibraryPrefs.save = lambda self: self.write_through()

    def _home(self):
        w = self.win
        w.prefs.dashboard = nx.dash_default()                    # not the user's own layout
        w.prefs.density = 'comfortable'
        w.prefs.layouts, w.prefs.active, w.prefs.base = [], None, None
        w.prefs.v1_taken = False
        w.prefs._dashboard_v1 = None
        w.prefs._data.pop('dashboard_v1', None)
        d = w.dashboard
        d.set_density('comfortable')
        w.go(w.HOME)
        d.refresh()
        QApplication.processEvents()
        return w, d

    @staticmethod
    def _flush():
        from PyQt6.QtCore import QEvent
        QApplication.processEvents()
        QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)

    def _item(self, kind):
        return next(i for i in self.win.prefs.dashboard if i['id'] == kind)

    def _prompt(self, text):
        m = self.win.modal
        self.assertTrue(m.isVisible())
        m.field.setText(text)
        m.primary.click()
        self._flush()

    def test_customise_shows_the_panel(self):
        w, d = self._home()
        bar = d.layouts_bar
        self.assertFalse(bar.isVisible())
        self.assertTrue(d.panel.isHidden())
        d.set_editing(True)
        self.assertTrue(d.panel.isVisible())
        self.assertEqual(d.panel.current_tab(), 'widgets')            # opens on Widgets
        d.panel.set_tab('layouts')
        self._flush()
        self.assertTrue(bar.isVisible())
        self.assertEqual([b.property('name') for b in bar.preset_btns.values()],
                         ["Cinematic", "Dashboard", "Minimal", "Shelf-first", "Stats"])
        self.assertTrue(bar.empty_note.isVisible())
        self.assertTrue(bar.btn_save.isVisible())
        self.assertTrue(bar.btn_old.isHidden())                      # nothing to offer
        self.assertTrue(bar.manage.isHidden())
        self.assertTrue(d.panel.isAncestorOf(d.add_row_host))        # Add widgets: Widgets tab
        self.assertFalse(bar.isAncestorOf(d.add_row_host))
        self.assertFalse(d.gallery.tile('system').on_home)          # hidden in Cinematic (w-158)
        d.set_editing(False)
        self.assertFalse(bar.isVisible())
        self.assertTrue(d.panel.isHidden())

    def test_presets_show_packed_thumbnails(self):
        """w-157: Start from lists each preset as a row with its own packed
        thumbnail (the Stage in the tide gradient), name and tip; Density is a
        two-way switch in the same tab."""
        w, d = self._home()
        d.set_editing(True)
        d.panel.set_tab('layouts')
        self._flush()
        bar = d.layouts_bar
        self.assertTrue(bar.isVisible())
        for key, name, tip in nx.layouts.PRESETS:
            row = bar.preset_btns[key]
            self.assertEqual(row.objectName(), "PresetRow")
            self.assertTrue(row.isVisible(), key)
            self.assertLessEqual(row.width(), d.panel.width())
            thumb = bar.thumbs[key]
            self.assertEqual((thumb.width(), thumb.height()),
                             (nx.scaled(60), nx.scaled(44)))
            self.assertEqual(thumb.cells, nx.layouts.preset_thumb(nx.dash_preset(key)))
            self.assertEqual(row.property('name'), name)
            self.assertEqual(bar.tips[key].text(), tip)
            self.assertEqual(bar.names[key].text(), name)
        self.assertEqual(bar.thumbs['stats'].anchor_ids(), [])        # Stats has no Stage
        self.assertEqual(bar.thumbs['cinematic'].anchor_ids(), ['stage'])
        self.assertEqual(bar.preset_note.text(), nx.layouts_bar.PRESET_NOTE)
        # Density
        self.assertEqual(bar.density_seg.current(), 'comfortable')
        self.assertIn("Home only", bar.density_note.text())
        bar.density_seg.item('compact').click()
        self.assertEqual((w.prefs.density, d.density), ('compact', 'compact'))
        d.set_density('comfortable')
        self.assertEqual(bar.density_seg.current(), 'comfortable')
        d.set_editing(False)

    def test_preset_rows_fit_their_tips(self):
        """w-157: a preset row is as tall as its name and wrapped tip need
        (and its thumbnail), at any Size, so a long tip never clips."""
        w, d = self._home()
        d.set_editing(True)
        d.panel.set_tab('layouts')
        old = w.prefs.appearance
        try:
            for size in (1.0, 1.25):
                nx.apply_appearance({**old, 'size': size})
                nx.build_stylesheet()
                for _ in range(4):
                    QApplication.processEvents()
                bar = d.layouts_bar
                for key in bar.preset_btns:
                    row = bar.preset_btns[key]
                    lay = row.layout()
                    m = lay.contentsMargins()
                    text_w = row.width() - m.left() - m.right() - lay.spacing() \
                        - bar.thumbs[key].width()
                    need = bar.names[key].sizeHint().height() \
                        + bar.tips[key].heightForWidth(text_w) + m.top() + m.bottom()
                    self.assertGreaterEqual(row.height(), need, (size, key))
                    self.assertGreaterEqual(row.height(), bar.thumbs[key].height()
                                            + m.top() + m.bottom(), (size, key))
        finally:
            nx.apply_appearance(old)
            nx.build_stylesheet()
        d.set_editing(False)

    def test_picking_a_preset_saves_the_current_layout_once(self):
        w, d = self._home()
        d.set_editing(True)
        d.panel.set_tab('layouts')
        bar = d.layouts_bar
        bar.preset_btns['dashboard'].click()
        self._flush()
        pr = w.prefs
        self.assertEqual([lt['name'] for lt in pr.layouts], ["Before Dashboard"])
        self.assertTrue(pr.layouts[0]['auto'])
        self.assertEqual(pr.layouts[0]['items'], nx.dash_default())
        self.assertEqual((pr.active, pr.base), (None, None))
        self.assertEqual(self._item('stage')['size'], 'wide')
        self.assertEqual((pr.density, d.density), ('compact', 'compact'))
        self.assertTrue(d.widgets['save'].isVisible())
        chip = bar.layout_btns[0]
        self.assertEqual(chip.property('auto'), 'true')
        self.assertFalse(chip.isChecked())
        self.assertIn("Saved for you before a preset was picked", chip.toolTip())
        bar.preset_btns['cinematic'].click()                          # Dashboard saved first
        bar.preset_btns['dashboard'].click()                          # Cinematic already is
        self._flush()
        self.assertEqual([lt['name'] for lt in pr.layouts],
                         ["Before Dashboard", "Before Cinematic"])
        # Reset: the preset Home last started from (Dashboard), saved layouts untouched
        self.assertEqual(pr.preset, 'dashboard')
        d._edit('stage', 'size')
        d.set_density('comfortable')
        self.assertNotEqual(pr.dashboard, nx.dash_preset('dashboard'))
        d._reset()
        self.assertEqual(pr.dashboard, nx.dash_preset('dashboard'))
        self.assertEqual((pr.density, d.density), ('compact', 'compact'))
        self.assertEqual(len(pr.layouts), 2)
        d.set_editing(False)

    def test_stats_preset_applies(self):
        """w-141: Stats has no Stage, the Stats widgets and Friends in order, compact."""
        w, d = self._home()
        d.set_editing(True)
        d.panel.set_tab('layouts')
        d.layouts_bar.preset_btns['stats'].click()
        self._flush()
        pr = w.prefs
        shown = [(i['id'], i['size']) for i in pr.dashboard if not i['hidden']]
        self.assertEqual(shown, [('heatmap', 'full'), ('onthisday', 'small'), ('pick', 'small'),
                                 ('milestones', 'small'), ('backlog', 'wide'),
                                 ('friends', 'small'), ('spacemap', 'full')])
        self.assertTrue(self._item('stage')['hidden'])
        self.assertEqual(self._item('pick')['style'], 'today')
        self.assertEqual((pr.density, d.density), ('compact', 'compact'))
        self.assertEqual([lt['name'] for lt in pr.layouts], ["Before Stats"])
        d.set_editing(False)

    def test_full_with_nothing_saved_for_you(self):
        w, d = self._home()
        pr = w.prefs
        for i in range(12):
            pr.add_layout(f"Mine {i}", nx.dash_preset('minimal') if i else nx.dash_default(),
                          save=False)
        pr.dashboard = nx.dash_preset('shelves')
        d.set_editing(True)
        d.panel.set_tab('layouts')
        self._flush()
        bar = d.layouts_bar
        self.assertFalse(bar.btn_save.isEnabled())
        self.assertIn("12 layouts is the most", bar.btn_save.toolTip())
        self.assertTrue(bar.full_note.isVisible())
        bar.preset_btns['cinematic'].click()
        self._flush()
        self.assertEqual(pr.dashboard, nx.dash_preset('shelves'))     # nothing lost
        self.assertIn("Delete one first", bar.preset_note.text())
        d.set_editing(False)

    def test_save_as_rename_and_delete_through_the_modal(self):
        w, d = self._home()
        d.set_editing(True)
        d.panel.set_tab('layouts')
        bar = d.layouts_bar
        bar.btn_save.click()
        self.assertEqual(w.modal.title.text(), "Save as a layout")
        self._prompt("Couch")
        pr = w.prefs
        self.assertEqual((pr.active, pr.base), ("Couch", "Couch"))
        self.assertTrue(bar.layout_btns[0].isChecked())
        self.assertTrue(bar.manage.isVisible())
        self.assertEqual((bar.m_name.text(), bar.m_rule.text()), ("Couch", "no time rule"))
        self.assertEqual(bar.btn_time.text(), "Switch by time…")
        # Edits write through to the active layout
        d._edit('news', 'show')
        self.assertFalse(next(i for i in pr.layout("Couch")['items'] if i['id'] == 'news')['hidden'])
        bar.btn_rename.click()
        self.assertEqual(w.modal.field.text(), "Couch")
        self._prompt("Desk & co")
        self.assertEqual(pr.active, "Desk & co")
        self.assertEqual(bar.layout_btns[0].text(), "Desk && co")
        bar.btn_delete.click()
        m = w.modal
        self.assertEqual(m.title.text(), "Delete “Desk & co”?")
        self.assertIs(m.default_focus(), m.btn_cancel)               # a danger question
        m.primary.click()
        self._flush()
        self.assertEqual((pr.layouts, pr.active), ([], None))
        self.assertTrue(bar.manage.isHidden())
        self.assertTrue(bar.empty_note.isVisible())
        self.assertFalse(self._item('news')['hidden'])                # Home stays as it is
        d.set_editing(False)

    def test_time_rule_modal(self):
        w, d = self._home()
        w.prefs.save_as("Couch")
        w.prefs.add_layout("Friends night", nx.dash_default(), save=False)
        w.prefs.set_rule("Friends night", {'from': '19:00', 'to': '23:00'})
        d.set_editing(True)
        d.panel.set_tab('layouts')
        bar = d.layouts_bar
        bar.btn_time.click()
        m = w.modal
        self.assertEqual((m.title.text(), m.sub.text()),
                         ("Switch by time", "Home switches to “Couch”"))
        self.assertTrue(m.btn_extra.isHidden())                      # no rule yet
        body = m.scroll.widget().findChild(nx.TimeRuleBody)
        self.assertIs(m.default_focus(), body.first())
        self.assertEqual(body.rule(), {'from': '20:00', 'to': '06:00'})
        self.assertIn("Overlaps “Friends night”", body.warn.text())
        f, t = body.fields
        t.set_value('20:00')
        body._changed()
        self.assertFalse(m.primary.isEnabled())
        self.assertEqual(body.note.text(), "Pick two different times.")
        t.btns[1].click()                                             # hour 21
        f.btns[3].click()                                             # minutes 15
        f.btns[2].click()
        f.btns[2].click()                                             # 45, no hour change
        self.assertEqual(body.rule(), {'from': '20:45', 'to': '21:00'})
        self.assertTrue(m.primary.isEnabled())
        m.primary.click()
        self._flush()
        self.assertEqual(w.prefs.layout("Couch")['rule'], {'from': '20:45', 'to': '21:00'})
        self.assertEqual(bar.m_rule.text(), "switches from 20:45 to 21:00")
        self.assertEqual(bar.btn_time.text(), "Change time…")
        bar.btn_time.click()
        self.assertTrue(m.btn_extra.isVisible())
        self.assertEqual(m.btn_extra.text(), "Remove rule")
        m.btn_extra.click()
        self._flush()
        self.assertNotIn('rule', w.prefs.layout("Couch"))
        d.set_editing(False)

    def test_my_old_home_is_offered_once(self):
        w, d = self._home()
        v1 = [{'id': 'jump', 'size': 'full'}, {'id': 'news', 'size': 'wide'},
              {'id': 'system', 'size': 'small', 'hidden': True}]
        w.prefs._data['dashboard_v1'] = v1
        d.set_editing(True)
        d.panel.set_tab('layouts')
        self._flush()
        bar = d.layouts_bar
        self.assertTrue(bar.btn_old.isVisible())
        bar.btn_old.click()
        self._flush()
        pr = w.prefs
        old = pr.layout("My old Home")
        self.assertEqual(old['items'], nx.dash_normalize(v1, version=1))
        self.assertEqual((pr.active, pr.v1_taken), ("My old Home", True))
        self.assertEqual(self._item('news')['size'], 'wide')
        self.assertTrue(bar.btn_old.isHidden())
        self.assertIn("Before My old Home", [lt['name'] for lt in pr.layouts])
        pr.delete_layout("My old Home")
        d._sync_layouts()
        self.assertTrue(bar.btn_old.isHidden())                      # never offered again
        self.assertEqual(pr._data['dashboard_v1'], v1)               # never rewritten
        d.set_editing(False)

    def test_go_home_switches_by_time(self):
        from datetime import datetime
        w, d = self._home()
        pr = w.prefs
        pr.add_layout("Couch", nx.dash_preset('minimal'), 'compact', save=False)
        pr.set_rule("Couch", {'from': '20:00', 'to': '06:00'})
        clock = [datetime(2026, 11, 7, 21, 0)]
        mono = [1000.0]
        d.clock = lambda: clock[0]
        d.mono = lambda: mono[0]
        d._time_at = d._last_match = None              # the real clock looked once already

        def home(at=None, later=61):
            if at is not None:
                clock[0] = datetime(2026, 11, 7, *at)
            mono[0] += later
            w.go(w.LIBRARY)
            w.go(w.HOME)
        home()
        self.assertEqual((pr.active, pr.base), ("Couch", "My Home"))  # Home was kept first
        self.assertTrue(pr.layout("My Home")['auto'])
        self.assertEqual((self._item('stage')['size'], d.density), ('banner', 'compact'))
        home((10, 0), later=5)                                        # within the minute
        self.assertEqual(pr.active, "Couch")
        d._edit('news', 'show')                                       # edits stay on Couch
        self.assertFalse(next(i for i in pr.layout("Couch")['items']
                              if i['id'] == 'news')['hidden'])
        home((10, 0))                                                  # window over: base
        self.assertEqual(pr.active, "My Home")
        self.assertEqual((self._item('stage')['size'], d.density), ('cinematic', 'comfortable'))
        home((21, 0))
        self.assertEqual(pr.active, "Couch")
        d.switch_layout([lt['name'] for lt in pr.layouts].index("My Home"))   # by hand
        home((22, 0))
        self.assertEqual(pr.active, "My Home")                        # a manual pick sticks
        # Skipped while customising or with a modal open
        home((10, 0))
        home((21, 0))
        self.assertEqual(pr.active, "Couch")
        d.set_editing(True)
        d.panel.set_tab('layouts')
        home((10, 0))
        self.assertEqual(pr.active, "Couch")
        d.set_editing(False)
        w.modal.ask("Q", "t", "Yes", lambda: None)
        home((10, 0))
        self.assertEqual(pr.active, "Couch")
        w.modal.cancel()
        home((10, 0))
        self.assertEqual(pr.active, "My Home")

    def test_apply_layout_is_fast_and_rebuilds_nothing(self):
        import time as _t
        w, d = self._home()
        ids = {k: id(v) for k, v in d.widgets.items()}
        art = id(d.stage.art)
        best = 1.0
        for name in ('dashboard', 'shelves', 'minimal', 'cinematic') * 2:
            t0 = _t.perf_counter()
            d.apply_layout(nx.dash_preset(name), 'compact' if name == 'dashboard' else None)
            best = min(best, _t.perf_counter() - t0)
            QApplication.processEvents()
        self.assertLess(best, 0.1)
        self.assertEqual({k: id(v) for k, v in d.widgets.items()}, ids)
        self.assertEqual(id(d.stage.art), art)

    def test_apply_layout_clears_a_stage_pick(self):
        w, d = self._home()
        g = w._games[0]
        self.assertTrue(d.stage.show_pick(g, 'any'))
        d.apply_layout(nx.dash_preset('minimal'))
        self.assertIsNone(d.stage.picked)

    def test_focus_stays_on_the_pressed_chip(self):
        w, d = self._home()
        pr = w.prefs
        pr.add_layout("Couch", nx.dash_preset('minimal'), save=False)
        pr.add_layout("Desk", nx.dash_preset('dashboard'), 'compact', save=False)
        d.set_editing(True)
        d.panel.set_tab('layouts')
        self._flush()
        bar = d.layouts_bar
        chips = list(bar.layout_btns)
        w.activateWindow()
        chips[1].setFocus()
        QApplication.processEvents()
        if QApplication.focusWidget() is not chips[1]:
            self.skipTest("offscreen gave no focus")
        chips[1].click()
        self._flush()
        self.assertEqual(pr.active, "Desk")
        self.assertEqual(bar.layout_btns, chips)                      # kept, not rebuilt
        self.assertTrue(chips[1].isChecked())
        self.assertIs(QApplication.focusWidget(), chips[1])
        self.assertEqual(self._item('stage')['size'], 'wide')
        d.set_editing(False)


@unittest.skipIf(nx is None, "PyQt6 not available")
class HomeFeedTests(unittest.TestCase):
    """w-138: Home refreshes widgets by feed (midnight, hour, sessions,
    library, insights); its timers run only while Home shows."""
    D1, D2 = datetime(2026, 11, 16).date(), datetime(2026, 11, 17).date()

    @classmethod
    def setUpClass(cls):
        cls._saved = (nx.cli_json, nx.LibraryPrefs.save, nx.CliQuery)
        set_gui('cli_json', lambda *a, **k: None)
        nx.LibraryPrefs.save = lambda self: None
        set_gui('CliQuery', lambda *a, **k: None)

    @classmethod
    def tearDownClass(cls):
        set_gui('cli_json', cls._saved[0])
        nx.LibraryPrefs.save = cls._saved[1]
        set_gui('CliQuery', cls._saved[2])

    def setUp(self):
        from nexus.gui import home_feed
        self.hf = home_feed
        self.day = self.D1
        for name, ret in (('power_caps', set()), ('power', True), ('bluetooth_pads', []),
                          ('bluetooth_disconnect', True)):
            p = mock.patch(f'nexus.platform.{name}', return_value=ret)
            p.start()
            self.addCleanup(p.stop)
        p = mock.patch.object(nx.MainWindow, '_poll_running', lambda self: None)
        p.start()
        self.addCleanup(p.stop)
        p = patch_gui('today', lambda: self.day, home='home_feed')
        p.start()
        self.addCleanup(p.stop)
        self.win = nx.MainWindow()
        self.win.resize(1300, 850)
        self.win.prefs.close_to_tray_set = True
        self.win.show()
        self.win._on_library({'games': fake_games(), 'disks': []}, '')
        self.win.prefs.dashboard = nx.dash_kind_defaults()
        self.win.dashboard.refresh()
        QApplication.processEvents()
        self.feed = self.win.dashboard.feed

    def tearDown(self):
        from PyQt6.QtCore import QEvent
        stop_leftovers(self.win.jobs)
        self.win.close()
        self.win.deleteLater()
        QApplication.processEvents()
        QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)

    def test_midnight_refreshes_fed_widgets(self):
        w, d = self.win, self.win.dashboard
        self.feed.set_live(True)
        week = d.widgets['week']
        with mock.patch.object(week, 'fill') as fill:
            self.day = self.D2
            self.feed._on_midnight()
            w._flush_dashboard()
            self.assertTrue(fill.called)
        self.assertTrue(self.feed._midnight.isActive())          # armed for the next night
        self.day = self.D2
        with mock.patch.object(d.widgets['week'], 'fill') as fill:
            self.feed._on_midnight()                             # the same day again: nothing
            w._flush_dashboard()
            self.assertFalse(fill.called)

    def test_midnight_timer_aims_a_second_past_midnight(self):
        with mock.patch.object(self.hf, 'now', lambda: datetime(2026, 11, 16, 23, 59, 0)):
            self.feed.set_live(True)
        self.assertEqual(self.feed._midnight.interval(), 61000)

    def test_timers_only_while_home_shows(self):
        w, feed = self.win, self.feed
        w.go(w.HOME)
        QApplication.processEvents()
        self.assertTrue(feed._hourly.isActive() and feed._midnight.isActive())
        w.go(w.LIBRARY)
        self.assertFalse(feed._hourly.isActive() or feed._midnight.isActive())
        w.go(w.HOME)
        self.assertTrue(feed._hourly.isActive())
        with mock.patch.object(w, 'isMinimized', return_value=True):
            w._sync_presence()
        self.assertFalse(feed._hourly.isActive() or feed._midnight.isActive())
        w._sync_presence()
        self.assertTrue(feed._hourly.isActive())
        w._theatre = True
        w._sync_presence()
        self.assertFalse(feed._hourly.isActive())
        w._theatre = False

    def test_day_change_after_suspend_fires_on_show(self):
        w, feed = self.win, self.feed
        feed.set_live(True)
        feed.set_live(False)                                     # a page, or the lid closed
        self.day = self.D2
        with mock.patch.object(w, 'dash_update') as upd:
            feed.set_live(True)
        upd.assert_called_once_with('midnight')
        with mock.patch.object(w, 'dash_update') as upd:
            feed.set_live(False)
            feed.set_live(True)                                  # same day: no refresh
        upd.assert_not_called()

    def test_insights_ask_first_inside_fill(self):
        """A fresh memo calls back before cli_json returns: the answer is
        stored for the fill that is about to run, and nothing is queued."""
        from nexus.gui import dashboard
        w, d = self.win, self.win.dashboard
        payload = {'v': 1, 'today': '2026-11-16'}
        order, asked = [], []
        week = d.widgets['week']

        def cli(args, cb, *a, **k):
            if args == ['--insights', '--json']:
                asked.append(k.get('ttl'))
                order.append('ask')
                cb(payload, '')

        with mock.patch.dict(dashboard.FED_BY, {'insights': {'week'}}), \
                patch_gui('cli_json', cli), mock.patch.object(w, 'dash_update') as upd, \
                mock.patch.object(week, 'fill', lambda hub: order.append('fill')):
            d.refresh(['week'])
        self.assertEqual(order, ['ask', 'fill'])
        self.assertEqual(asked, [300])
        self.assertEqual(self.feed.data, payload)
        upd.assert_not_called()
        late = []
        with mock.patch.dict(dashboard.FED_BY, {'insights': {'week'}}), \
                patch_gui('cli_json', lambda args, cb, *a, **k: late.append(cb)), \
                mock.patch.object(w, 'dash_update') as upd:
            d.refresh(['week'])
            late[0]({'v': 1, 'today': '2026-11-17'}, '')         # the answer comes later
        upd.assert_called_once_with('insights')
        self.assertEqual(self.feed.data['today'], '2026-11-17')

    def test_no_ask_without_insights_widget(self):
        asked = []
        with patch_gui('cli_json', lambda args, cb, *a, **k: asked.append(args)):
            self.win.dashboard.refresh()
            self.feed.poke('midnight', 'hour', 'sessions', 'library')
            self.win._flush_dashboard()
        self.assertNotIn(['--insights', '--json'], asked)

    def test_week_reasks_after_midnight(self):
        w, d = self.win, self.win.dashboard
        week = d.widgets['week']
        asked = []
        hist = {'since': '2026-10-01', 'periods': {'today': '2026-11-16', 'week': {
            'minutes': 60, 'games': [], 'days': []}}}
        with patch_gui('cli_json', lambda args, cb, *a, **k: asked.append(args)):
            week._hist, week._asked = hist, time.monotonic()
            week.size_ = 'small'
            week.fill(w)
            self.assertNotIn(['--history', '--json'], asked)         # same day, asked lately
            self.day = self.D2
            week.fill(w)
            self.assertIn(['--history', '--json'], asked)            # the week has moved on


class HomeCustomise(unittest.TestCase):
    """w-157: Customise is a panel docked at the right of Home, with Undo,
    Reset and Done and a rail to fold into. Home changes as you go."""
    tearDownClass = classmethod(Window.tearDownClass.__func__)
    setUp = Window.setUp
    tearDown = Window.tearDown
    _home = HomeLayouts._home
    _flush = staticmethod(HomeLayouts._flush)
    _item = HomeLayouts._item
    _prompt = HomeLayouts._prompt

    @classmethod
    def setUpClass(cls):
        Window.setUpClass.__func__(cls)
        nx.LibraryPrefs.save = lambda self: self.write_through()

    def test_panel_docks_beside_home_while_editing(self):
        from nexus.gui.customise_panel import HomePage
        w, d = self._home()
        w.resize(1440, 900)
        QApplication.processEvents()
        page = w.pages[w.HOME]
        self.assertIsInstance(page, HomePage)
        self.assertIs(d.panel.parentWidget(), page)
        self.assertIs(w.current(), w.HOME)
        self.assertTrue(d.panel.isHidden())
        self.assertTrue(d.btn_edit.isVisible())
        self.assertFalse(hasattr(d, 'btn_reset') or hasattr(d, 'btn_density'))
        wide = w.homeview.width()
        d.btn_edit.click()
        self._flush()
        self.assertTrue(d.editing)
        self.assertTrue(d.panel.isVisible())
        self.assertTrue(d.btn_edit.isHidden())
        self.assertEqual(d.panel.width(), nx.scaled(328))
        self.assertGreater(d.panel.mapTo(w, d.panel.rect().topLeft()).x(),
                           w.homeview.mapTo(w, w.homeview.rect().topLeft()).x())
        self.assertEqual(w.homeview.width(), wide - nx.scaled(328))   # Home keeps what is left
        self.assertTrue(d.panel.isAncestorOf(d.add_row_host))
        self.assertIs(d.panel.pages.currentWidget().isVisible() and d.panel.pages.currentWidget(),
                      d.panel.pages.widget(0))
        # Done: the button is back and has the focus the panel had
        d.panel.btn_done.setFocus()
        d.panel.btn_done.click()
        self._flush()
        self.assertFalse(d.editing)
        self.assertTrue(d.panel.isHidden())
        self.assertTrue(d.btn_edit.isVisible())
        self.assertIs(QApplication.focusWidget(), d.btn_edit)
        self.assertEqual(w.homeview.width(), wide)

    def test_escape_and_theatre_leave_panel_hidden(self):
        w, d = self._home()
        d.set_editing(True)
        self._flush()
        self.assertTrue(d.panel.isVisible())
        w._escape()
        self._flush()
        self.assertFalse(d.editing)
        self.assertTrue(d.panel.isHidden())
        self.assertTrue(d.btn_edit.isVisible())
        # the panel lives in the desk's Home page: Theatre never shows it
        d.set_editing(True)
        w.set_theatre(True)
        self._flush()
        self.assertFalse(d.panel.isVisible())
        w.set_theatre(False)
        d.set_editing(False)

    def _shown(self, d):
        return [dict(i) for i in d.items]

    def test_undo_steps_back_moves_size_density_and_preset(self):
        w, d = self._home()
        pr, p = w.prefs, d.panel
        d.set_editing(True)
        self.assertFalse(p.btn_undo.isEnabled())                      # nothing to take back yet
        start = self._shown(d)
        d._edit('stage', 'size')                                      # a size
        sized = self._shown(d)
        self.assertNotEqual(sized, start)
        self.assertTrue(p.btn_undo.isEnabled())
        d._edit('week', 'down')                                       # a move
        moved = self._shown(d)
        self.assertNotEqual([i['id'] for i in moved], [i['id'] for i in sized])
        d.layouts_bar.density_seg.item('compact').click()             # density
        self.assertEqual((pr.density, d.density), ('compact', 'compact'))
        d.layouts_bar.preset_btns['minimal'].click()                  # a preset
        self.assertEqual(pr.preset, 'minimal')
        self.assertEqual(self._item('stage')['size'], 'banner')
        self.assertEqual([lt['name'] for lt in pr.layouts], ["Before Minimal"])
        self.assertTrue(p.btn_undo.isEnabled())
        p.btn_undo.click()                                            # back to before the preset
        self.assertEqual((self._shown(d), pr.preset, pr.density), (moved, None, 'compact'))
        self.assertEqual(d.density, 'compact')
        self.assertEqual([lt['name'] for lt in pr.layouts], ["Before Minimal"])   # kept
        p.btn_undo.click()                                            # before the density
        self.assertEqual((self._shown(d), pr.density, d.density), (moved, 'comfortable',
                                                                   'comfortable'))
        self.assertEqual(d.layouts_bar.density_seg.current(), 'comfortable')
        p.btn_undo.click()                                            # before the move
        self.assertEqual(self._shown(d), sized)
        p.btn_undo.click()                                            # before the size
        self.assertEqual(self._shown(d), start)
        self.assertFalse(p.btn_undo.isEnabled())                      # the stack is empty
        d.undo()                                                      # and Undo does nothing
        self.assertEqual(self._shown(d), start)
        # a card's size really went back on screen
        self.assertEqual(d.widgets['stage'].size_, start[0]['size'] if start[0]['id'] == 'stage'
                         else self._item('stage')['size'])
        d.set_editing(False)

    def test_reset_restores_the_preset_and_can_be_undone(self):
        w, d = self._home()
        pr, p = w.prefs, d.panel
        d.set_editing(True)
        d.layouts_bar.preset_btns['stats'].click()
        self.assertEqual((pr.preset, pr.density), ('stats', 'compact'))
        d._edit('pick', 'hide')
        d.layouts_bar.density_seg.item('comfortable').click()
        self.assertNotEqual(pr.dashboard, nx.dash_preset('stats'))
        edited = self._shown(d)
        p.btn_reset.click()
        self.assertEqual(pr.dashboard, nx.dash_preset('stats'))
        self.assertEqual((pr.density, d.density), ('compact', 'compact'))
        self.assertEqual(pr.preset, 'stats')                          # still where it started
        p.btn_undo.click()                                            # Reset is one step
        self.assertEqual(self._shown(d), edited)
        self.assertEqual(pr.density, 'comfortable')
        # with no preset picked: Cinematic, as before
        pr.preset = None
        d._edit('stage', 'size')
        p.btn_reset.click()
        self.assertEqual(pr.dashboard, nx.dash_default())
        self.assertEqual(pr.density, 'comfortable')
        # on a saved layout it writes through to it
        lt = pr.save_as("Mine")
        d._edit('stage', 'size')
        self.assertEqual(pr.active, 'Mine')
        p.btn_reset.click()
        self.assertEqual(pr.layout('Mine')['items'], nx.dash_default())
        d.set_editing(False)

    def test_undo_disabled_when_nothing_changed(self):
        w, d = self._home()
        p = d.panel
        d.set_editing(True)
        self.assertFalse(p.btn_undo.isEnabled())
        d._pick_density(d.density)                                    # the same spacing
        d._reset()                                                    # already the preset
        self.assertFalse(p.btn_undo.isEnabled())
        self.assertEqual(len(d.history), 0)
        d._edit('stage', 'size')
        self.assertTrue(p.btn_undo.isEnabled())
        d.set_editing(False)
        d.set_editing(True)                                           # a new Customise starts clean
        self.assertEqual(len(d.history), 0)
        self.assertFalse(p.btn_undo.isEnabled())
        self.assertFalse(p.rail_undo.isEnabled())

    def test_pad_focus_lands_in_panel_and_bar_before_card(self):
        w, d = self._home()
        p = d.panel
        w.activateWindow()
        d.btn_edit.setFocus()
        d.btn_edit.click()
        self._flush()
        f = QApplication.focusWidget()
        self.assertIs(f, p.tabs.item('widgets'))                      # opens on the Widgets tab
        p.fold(True)
        self.assertIs(QApplication.focusWidget(), p.rail_widgets)     # the matching rail button
        p.fold(False)
        self.assertIs(QApplication.focusWidget(), p.tabs.item('widgets'))
        # Tab order: the cards come first, then the panel
        order = []
        cur = p.tabs.item('widgets')
        for _ in range(400):
            cur = cur.previousInFocusChain()
            if cur.isVisibleTo(w) and cur.focusPolicy() & Qt.FocusPolicy.TabFocus:
                order.append(cur)
                if not p.isAncestorOf(cur):
                    break
        self.assertTrue(order and not p.isAncestorOf(order[-1]))
        self.assertTrue(w.homeview.isAncestorOf(order[-1]), order[-1])    # a card's control
        # in a card's edit bar the next stop is that card's body, not the panel
        from PyQt6.QtWidgets import QToolButton
        card = d.widgets['stage']
        last = [b for b in card.editbar.findChildren(QToolButton) if b.isVisibleTo(card)][-1]
        nxt = last.nextInFocusChain()
        while not (nxt.isVisibleTo(w) and nxt.focusPolicy() & Qt.FocusPolicy.TabFocus):
            nxt = nxt.nextInFocusChain()
        self.assertFalse(p.isAncestorOf(nxt))
        d.set_editing(False)

    def test_undo_after_rename_keeps_the_layout(self):
        w, d = self._home()
        pr = w.prefs
        d.set_editing(True)
        pr.save_as("Mine")
        d._sync_layouts()
        d._edit('stage', 'size')
        d._rename()
        self._prompt("Better")
        self.assertEqual(pr.active, "Better")
        d.undo()
        self.assertEqual((pr.active, pr.base), ("Better", "Better"))   # never a missing name
        self.assertIsNotNone(pr.layout(pr.active))
        d.set_editing(False)

    def test_undo_after_delete_never_points_at_a_missing_layout(self):
        w, d = self._home()
        pr = w.prefs
        d.set_editing(True)
        pr.save_as("Mine")
        d._sync_layouts()
        d._edit('stage', 'size')
        d._delete()
        w.modal.primary.click()
        self._flush()
        self.assertIsNone(pr.layout("Mine"))
        self.assertEqual(len(d.history), 0)
        d.undo()
        self.assertIn(pr.active, [None] + [lt['name'] for lt in pr.layouts])
        self.assertFalse(d.panel.btn_undo.isEnabled())
        d.set_editing(False)

    def test_open_moves_focus_into_the_panel_never_a_card(self):
        w, d = self._home()
        seen = []
        QApplication.instance().focusChanged.connect(lambda _o, n: seen.append(n))
        w.activateWindow()
        d.btn_edit.setFocus()
        d.btn_edit.click()
        self._flush()
        QApplication.instance().focusChanged.disconnect()
        for f in seen[1:]:
            self.assertTrue(f is None or d.panel.isAncestorOf(f) or f is d.btn_edit, f)
        self.assertIs(QApplication.focusWidget(), d.panel.tabs.item('widgets'))
        d.set_editing(False)

    def test_dock_follows_a_live_size_change(self):
        w, d = self._home()
        d.set_editing(True)
        p = d.panel
        old = nx.ui_scale()
        try:
            nx.apply_appearance({**w.prefs.appearance, 'size': 1.25})
            nx.build_stylesheet()
            QApplication.processEvents()
            self.assertEqual(p.width(), p.dock_width())
            p.fold(True)
            self.assertEqual(p.width(), p.dock_width())
            p.fold(False)
            self.assertEqual(p.width(), nx.scaled(328))
        finally:
            nx.apply_appearance(w.prefs.appearance)
            nx.build_stylesheet()
        d.set_editing(False)

    # ---- the gallery (w-158) ----
    def _gallery(self, w=None):
        w, d = self._home() if w is None else (w, w.dashboard)
        w.resize(1440, 900)
        d.set_editing(True)
        self._flush()
        w._flush_dashboard()                       # nothing pending moves the cards later
        d.relayout(force=True)
        self._flush()
        return w, d, d.gallery

    def test_gallery_add_is_one_undo_step(self):
        w, d, g = self._gallery()
        self.assertTrue(self._item('heatmap')['hidden'])
        t = g.tile('heatmap')
        self.assertFalse(t.on_home)
        before = self._shown(d)
        t.face.setFocus()
        t.face.click()
        self._flush()
        self.assertFalse(self._item('heatmap')['hidden'])
        self.assertEqual(self._item('heatmap')['size'], 'full')      # its own size
        self.assertTrue(t.on_home)
        self.assertTrue(t.tick.isVisibleTo(t))
        self.assertEqual(d.selected, 'heatmap')                       # its card is selected
        self.assertTrue(t.property('selected'))
        self.assertTrue(d.widgets['heatmap'].isVisible())
        self.assertEqual(len(d.history._stack), 1)                    # one Undo step
        d.undo()
        self.assertEqual(self._shown(d), before)
        self.assertFalse(p_can_undo(d))
        d.set_editing(False)

    def test_chip_adds_at_that_size(self):
        w, d, g = self._gallery()
        t = g.tile('heatmap')
        t.chip_btns['wide'].click()
        self._flush()
        self.assertEqual(self._item('heatmap')['size'], 'wide')
        self.assertFalse(self._item('heatmap')['hidden'])
        self.assertFalse(t.chips_host.isVisibleTo(t))                 # on Home now: no chips
        self.assertEqual(t.shape.size_, 'wide')
        d.set_editing(False)

    def test_on_home_tile_selects_and_reveals(self):
        w, d, g = self._gallery()
        t = g.tile('stage')
        self.assertTrue(t.on_home)
        before = self._shown(d)
        t.face.click()
        self._flush()
        self.assertEqual(d.selected, 'stage')
        self.assertTrue(t.property('selected'))
        self.assertTrue(d.widgets['stage'].editbar.isVisible())
        self.assertEqual(self._shown(d), before)                      # not an edit
        self.assertFalse(d.panel.btn_undo.isEnabled())
        d.select('pick')                                              # a card picked on Home
        self.assertTrue(g.tile('pick').property('selected'))
        self.assertFalse(t.property('selected'))
        d.set_editing(False)

    def test_payload_arrival_refreshes_row(self):
        w, d = self._home()
        d.feed.data = None
        d.feed._once = None
        asked = []
        with patch_gui('cli_json', lambda args, cb, *a, **k: asked.append((args, cb))):
            d.set_editing(True)
            self._flush()
            g = d.gallery
            self.assertNotIn('onthisday', g.recommended_kinds())
            self.assertEqual([a for a, _cb in asked if a[0] == '--insights'], [['--insights', '--json']])
            from nexus.gui.home_feed import today as _today
            day = _today()
            cb = next(cb for a, cb in asked if a[0] == '--insights')
            cb({'v': 1, 'today': day.isoformat(), 'on_this_day': [
                {'slug': 'alpha', 'name': 'Alpha', 'years_ago': 2, 'date': '2024-01-01',
                 'minutes': 90.0}]}, '')
            w._flush_dashboard()
            self._flush()
            self.assertIn('onthisday', g.recommended_kinds())
            self.assertEqual(g.rec_tiles['onthisday'].note.text(), "Alpha, 2 years ago today")
            d.set_editing(False)
            d.set_editing(True)                                       # once: no second ask
            self.assertEqual(len([a for a, _cb in asked if a[0] == '--insights']), 1)
        d.set_editing(False)

    def _drag(self, d, ev_type, kind='heatmap', size='full', at=None):
        from PyQt6.QtCore import QMimeData, QPointF
        from PyQt6.QtGui import QDragEnterEvent, QDragLeaveEvent, QDragMoveEvent, QDropEvent
        from nexus.gui.widget_gallery import MIME
        md = QMimeData()
        md.setData(MIME, f"{kind}:{size}".encode())
        acts = Qt.DropAction.CopyAction
        btn, mods = Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier
        if ev_type == 'leave':
            ev = QDragLeaveEvent()
        elif ev_type == 'drop':
            ev = QDropEvent(QPointF(at), acts, md, btn, mods)
        else:
            cls = QDragEnterEvent if ev_type == 'enter' else QDragMoveEvent
            ev = cls(at, acts, md, btn, mods)
        QApplication.sendEvent(d, ev)
        self._flush()
        return ev

    def _point_on(self, d, cid, lower=False):
        """A point in the Dashboard over card `cid`'s top (or bottom) half."""
        p = next(x for x in d.placed if x.id == cid)
        gr = d.grid.geometry()
        cols = d._cols
        colw = (gr.width() - (cols - 1) * d.grid.horizontalSpacing()) / cols
        x = gr.x() + p.col * (colw + d.grid.horizontalSpacing()) + 10
        y = gr.y() + p.y + (p.h * 3 // 4 if lower else p.h // 4)
        return QPoint(int(x), int(y))

    def test_drag_shows_slot_where_flow_places_it(self):
        w, d, g = self._gallery()
        ids = [x.id for x in d.placed]
        target = ids[2]
        ev = self._drag(d, 'enter', at=self._point_on(d, target))
        self.assertTrue(ev.isAccepted())
        at = self._point_on(d, target)              # from the placement the move sees
        self._drag(d, 'move', at=at)
        placed = [x.id for x in d.placed]
        self.assertIn('_drop', placed)
        self.assertTrue(d.drop_slot.isVisible())
        self.assertIn("Your year", d.drop_slot.title.text())
        order = [i for i in placed if i in ('_drop', target)]
        self.assertEqual(order, ['_drop', target], (d._drop, at, d.placed))   # the slot goes before it
        slot = next(x for x in d.placed if x.id == '_drop')
        self._drag(d, 'drop', at=at)
        card = next(x for x in d.placed if x.id == 'heatmap')
        self.assertEqual((card.col, card.span, card.y), (slot.col, slot.span, slot.y))
        d.set_editing(False)

    def test_drop_inserts_before_target_and_undoes(self):
        w, d, g = self._gallery()
        before = self._shown(d)
        target = [x.id for x in d.placed][1]
        at = self._point_on(d, target)
        self._drag(d, 'enter', kind='week', size='wide', at=at)
        self._drag(d, 'move', kind='week', size='wide', at=at)
        self._drag(d, 'drop', kind='week', size='wide', at=at)
        ids = [i['id'] for i in d.items if not i.get('hidden')]
        self.assertEqual(ids.index('week') + 1, ids.index(target))
        self.assertEqual(self._item('week')['size'], 'wide')
        self.assertNotIn('_drop', [x.id for x in d.placed])
        self.assertTrue(d.drop_slot.isHidden())
        self.assertEqual(d.selected, 'week')
        d.undo()
        self.assertEqual(self._shown(d), before)
        d.set_editing(False)

    def test_leave_clears_slot(self):
        w, d, g = self._gallery()
        at = self._point_on(d, [x.id for x in d.placed][1])
        self._drag(d, 'enter', at=at)
        self._drag(d, 'move', at=at)
        self.assertIn('_drop', [x.id for x in d.placed])
        self._drag(d, 'leave')
        self.assertNotIn('_drop', [x.id for x in d.placed])
        self.assertTrue(d.drop_slot.isHidden())
        # not customising: Home takes no drops
        d.set_editing(False)
        ev = self._drag(d, 'enter', at=at)
        self.assertFalse(ev.isAccepted())

    def test_drop_target_holds_at_one_point(self):
        w, d, g = self._gallery()
        points = [self._point_on(d, x.id, lower) for x in d.placed if x.id != 'stage'
                  for lower in (False, True)]
        for at in points:
            self._drag(d, 'enter', at=at)
            self._drag(d, 'move', at=at)
            first = d._drop
            n = []
            orig = d._relayout
            with mock.patch.object(d, '_relayout', lambda: (n.append(1), orig())):
                for _ in range(3):
                    self._drag(d, 'move', at=at)
                    self.assertEqual(d._drop, first, at)
            self.assertEqual(n, [], at)                               # no extra layout passes
            self._drag(d, 'leave')
        d.set_editing(False)

    def test_chip_add_keeps_focus_on_the_face(self):
        w, d, g = self._gallery()
        w.activateWindow()
        t = g.tile('heatmap')
        t.chip_btns['wide'].setFocus()
        self._flush()
        QTest.keyClick(t.chip_btns['wide'], Qt.Key.Key_Space)
        self._flush()
        self.assertTrue(t.on_home)
        self.assertIs(QApplication.focusWidget(), t.face)
        d.set_editing(False)

    def test_previews_pause_on_the_layouts_tab(self):
        w, d, g = self._gallery()
        g.cache.invalidate()
        g.open()
        self.assertGreater(g.cache.pending(), 0)
        d.panel.tabs.item('layouts').click()
        n = g.cache.pending()
        self._flush()
        self.assertEqual(g.cache.pending(), n)                        # nothing rendered meanwhile
        d.panel.tabs.item('widgets').click()
        self._flush()
        self.assertLess(g.cache.pending(), n)
        d.set_editing(False)

    def test_tile_mime_and_pixmap(self):
        from nexus.gui.widget_gallery import MIME, parse_mime
        w, d, g = self._gallery()
        t = g.tile('heatmap')
        md, pm = t.drag_data()
        self.assertEqual(bytes(md.data(MIME)).decode(), 'heatmap:full')
        self.assertEqual(parse_mime('heatmap:full'), ('heatmap', 'full'))
        self.assertIsNone(parse_mime('heatmap:small'))                # not one of its sizes
        self.assertFalse(pm.isNull())
        self.assertGreater(pm.height() / pm.devicePixelRatio(), t.box.height())   # + the strip
        d.set_editing(False)

    def test_pad_walks_tiles_and_chips(self):
        w, d, g = self._gallery()
        w.activateWindow()
        sp = w.spatial
        g.search.setFocus()
        nxt = sp.move(g.search, Qt.Key.Key_Down)
        self.assertTrue(g.filter.isAncestorOf(nxt), nxt)
        seen = set()
        cur = nxt
        for _ in range(40):
            cur = sp.move(cur, Qt.Key.Key_Down)
            if cur is None:
                break
            seen.add(type(cur).__name__)
            focus_and_reveal_like(cur)
        self.assertIn('TileFace', seen)
        self.assertIn('SizeChip', seen)
        d.set_editing(False)

    def test_focus_kept_after_add(self):
        w, d, g = self._gallery()
        w.activateWindow()
        t = g.tile('heatmap')
        t.face.setFocus()
        self._flush()
        QTest.keyClick(t.face, Qt.Key.Key_Space)
        self._flush()
        self.assertTrue(t.on_home)
        self.assertIs(QApplication.focusWidget(), t.face)
        d.set_editing(False)

    def test_filter_hiding_focused_tile_moves_focus(self):
        w, d, g = self._gallery()
        w.activateWindow()
        t = g.tile('heatmap')
        t.face.setFocus()
        self._flush()
        g.set_filter('on')                                            # heatmap is not on Home
        self._flush()
        self.assertFalse(t.isVisibleTo(g))
        self.assertIs(QApplication.focusWidget(), g.filter.item('on'))
        g.set_filter('all')
        g.search.setText("week")
        g.tile('week').face.setFocus()
        g.search.setText("zzz")
        self._flush()
        self.assertTrue(g.filter.isAncestorOf(QApplication.focusWidget()))
        g.search.setText("")
        d.set_editing(False)


    def test_panel_folds_to_rail_and_back(self):
        w, d = self._home()
        p = d.panel
        self.assertIsInstance(p, nx.CustomisePanel)
        self.assertIsNotNone(p.parentWidget())
        full, rail = nx.scaled(328), nx.scaled(56)
        self.assertEqual((p.dock_width(), p.is_folded()), (full, False))
        seen = []
        p.folded.connect(seen.append)
        p.fold(True)
        self.assertEqual((p.dock_width(), p.is_folded(), p.pages.currentIndex()), (rail, True, 1))
        self.assertEqual(p.width(), rail)
        self.assertEqual(seen, [True])
        p.fold(True)                                                  # nothing to do
        self.assertEqual(seen, [True])
        p.fold(False)
        self.assertEqual((p.dock_width(), p.pages.currentIndex()), (full, 0))
        self.assertEqual(seen, [True, False])
        # the rail's Layouts opens the panel on that tab
        p.fold(True)
        p.rail_layouts.click()
        self.assertEqual((p.is_folded(), p.current_tab(), p.stack.currentIndex()),
                         (False, 'layouts', 1))
        p.open()
        self.assertEqual((p.is_folded(), p.current_tab(), p.stack.currentIndex()),
                         (False, 'widgets', 0))
        # Undo is off until there is something to take back
        p.set_can_undo(False)
        self.assertFalse(p.btn_undo.isEnabled())
        self.assertFalse(p.rail_undo.isEnabled())
        p.set_can_undo(True)
        self.assertTrue(p.btn_undo.isEnabled() and p.rail_undo.isEnabled())


@unittest.skipIf(nx is None, "PyQt6 not available")
class MakeRoomSheet(unittest.TestCase):
    """Make room before an install (w-192): the sheet from `--make-room`,
    the uninstall chain (one job at a time, stops on a failure) and the
    question once there's room. No job ever runs: submit is recorded."""
    setUpClass = classmethod(Window.setUpClass.__func__)
    tearDownClass = classmethod(Window.tearDownClass.__func__)
    setUp_window = Window.setUp
    tearDown = Window.tearDown
    _pipeline_data = Window._pipeline_data
    GB = 1 << 30

    def setUp(self):
        self.setUp_window()
        self.submitted = []
        self.win.jobs.submit = lambda job: self.submitted.append(job) or job
        self.calls = []
        self.answers = []
        def cli(a, cb, *_x, **_k):             # only --make-room answers; the rest wait
            if a[0] == '--make-room':
                self.calls.append(a)
                cb(self.answers.pop(0), None)
        p = patch_gui('cli_json', cli)
        p.start()
        self.addCleanup(p.stop)

    def row(self, slug, gb, why=None, saves='found', pick=False, last='2025-01-01T00:00:00'):
        return {'slug': slug, 'title': slug.title(), 'bytes': gb * self.GB, 'last_played': last,
                'saves': saves, 'why': why, 'pick': pick}

    def answer(self, free=10, rows=None, need=12):
        rows = rows if rows is not None else [
            self.row('alpha', 8, pick=True), self.row('beta', 6, pick=True),
            self.row('gamma', 20, why='no saves', saves='none'),
            self.row('delta', 30, why='in use')]
        return {'drives': [{'drive': '1', 'mount': '/games', 'path': '/games',
                            'need': need * self.GB, 'free': free * self.GB, 'of': [0], 'rows': rows,
                            'picks': [r['slug'] for r in rows if r['pick']],
                            'freed': 0, 'uncovered': 0}]}

    def m(self):
        return self.win._modal()

    def panel(self):
        p = self.win.room.panel
        self.assertTrue(p is not None and p.isVisible(), self.m().title.text())
        return p

    def tiles(self):
        """slug -> tile, in the picker or the progress."""
        return self.panel().tiles

    def tile(self, slug):
        return self.tiles()[slug]

    def click(self, text):
        """A modal button by its text's start, else a tile by its title."""
        m = self.m()
        b = next((b for b in (m.primary, m.btn_cancel, m.btn_extra)
                  if b.isVisible() and b.text().replace('&&', '&').startswith(text)), None)
        if b is None and self.win.room.panel is not None:
            b = next((t for t in self.win.room.panel.tiles.values()
                      if t.full.startswith(text)), None)
        self.assertIsNotNone(b, (m.title.text(), m.primary.text(), m.btn_cancel.text()))
        b.click()
        QApplication.processEvents()

    def said(self):
        m = self.m()
        return " ".join(lb.text() for lb in [m.title, m.sub, m.note]
                        + m.findChildren(QLabel, "ModalText") if not lb.isHidden())

    def sheet_rows(self):
        """The Grab sheet's rows' whole texts (an entry point; still a sheet)."""
        return [b.full for b in self.win.sheet.findChildren(QPushButton)
                if b.objectName() == 'SheetRow' and not b.isHidden()]

    def sections(self):
        return [lb.text() for lb in self.panel().findChildren(QLabel, "SheetSection")
                if lb.text()]

    def open(self, then=None, title=''):
        self.answers.append(self.answer())
        self.win.game('steam-1')['playing'] = True
        self.win.room.open([{'path': '/games/new', 'short_by': 10 * self.GB,
                             'incoming': 30 * self.GB}], then, title=title)
        QApplication.processEvents()

    def finish(self, state='done'):
        job = self.submitted[-1]
        job.state, job.step = state, "Done" if state == 'done' else "Failed (exit 1)"
        self.win.room._job_finished(job)        # (the window's own _job_done wants a real job)
        QApplication.processEvents()

    def toasts(self):
        p = mock.patch.object(self.win, 'toast')
        t = p.start()
        self.addCleanup(p.stop)
        return t

    def test_picks_ticked_no_saves_unticked(self):
        toast = self.toasts()
        self.open(title="Big Game")
        args = self.calls[0]
        # the shortfall plus the margin (a tenth of 30 GiB beats 2 GiB)
        self.assertEqual(args[:2], ['--make-room', f"/games/new={13 * self.GB}"])
        self.assertIn('steam-1', args[args.index('--keep') + 1].split(','))
        self.assertEqual(self.win.room.ticks, {'alpha', 'beta'})
        m = self.m()
        self.assertEqual(m.title.text(), "Make room for Big Game")
        self.assertTrue(m.sub.text().startswith("On /games · least recently played first"))
        self.assertEqual(m.note.text(),
                         "Saves are backed up before each game goes. Snapshots are kept.")
        self.assertEqual((m.btn_cancel.text(), m.primary.text()),
                         ("Not now", "Remove 2 games · 15.0 GB"))
        self.assertFalse(m.primary.icon().isNull())             # the board's trash
        self.assertIs(QApplication.focusWidget(), self.tile('alpha'))   # never on Remove
        self.assertTrue(self.tile('alpha').full.startswith("Alpha · 8.6 GB · played"))
        self.assertEqual(self.tile('gamma').full,
                         "Gamma · 21.5 GB · played 1y ago · no saves found")
        self.assertEqual(self.tile('delta').full, "Delta · 32.2 GB · played 1y ago · in use")
        self.click("Gamma")                                     # ticked by hand only
        self.assertEqual(self.win.room.ticks, {'alpha', 'beta', 'gamma'})
        self.assertEqual(m.primary.text(), "Remove 3 games · 36.5 GB")
        self.click("Delta")                                     # in use: never
        self.assertNotIn('delta', self.win.room.ticks)
        self.assertEqual(toast.call_args[0][0], "That game can't go now.")
        for slug in ('alpha', 'beta', 'gamma'):
            self.click(slug.title())
        self.assertEqual(m.primary.text(), "Remove")
        self.assertFalse(m.primary.isEnabled())                 # nothing ticked
        self.assertEqual(self.submitted, [])

    def test_picker_sections_ticks_and_locked_tiles(self):
        self.open()
        self.assertEqual(self.sections(), ["TICKED FOR YOU", "ALSO ON /GAMES", "CAN'T GO NOW"])
        t = self.tiles()
        self.assertEqual(list(t), ['alpha', 'beta', 'gamma', 'delta'])
        self.assertEqual([t[s].on for s in t], [True, True, False, False])
        self.assertEqual([t[s].locked for s in t], [False, False, False, True])
        self.assertEqual([t[s].pill.full for s in t],
                         ["Saves found", "Saves found", "No saves found", "In use"])
        self.assertEqual(t['gamma'].pill.property('state'), 'warning')
        self.assertEqual(t['alpha'].line.text(), "Played 1y ago")
        # The tiles stay in their section when the ticks change (focus stays).
        t['gamma'].setFocus()
        self.click("Gamma")
        self.assertIs(self.tiles()['gamma'], t['gamma'])
        self.assertTrue(t['gamma'].on)
        self.assertIs(QApplication.focusWidget(), t['gamma'])

    def test_grid_fits_the_window_again_on_resize(self):
        w = self.win
        self.open()
        base = self.panel().base_w
        size = w.size()
        w.resize(size.width(), 520)
        for _ in range(3):
            QApplication.processEvents()
        small = self.panel().tile_w
        self.assertLess(small, base)
        self.assertEqual(self.tile('alpha').cover.art_size()[0], small)
        w.resize(size.width(), 1000)
        for _ in range(3):
            QApplication.processEvents()
        self.assertEqual(self.panel().tile_w, base)

    def test_meter_numbers(self):
        self.open(title="Big Game")
        g = self.panel().gauges['1']
        self.assertEqual(g.texts(), ["15.0 GB", "freed of 12.9 GB needed", "Enough",
                                     "Free now 10.7 GB", "Ticked 15.0 GB",
                                     "Big Game fits here"])
        shares, mark = g.meter.shares()
        ax = 24 * 1.08                                   # free 10 + ticked 14 GiB, a little more
        self.assertAlmostEqual(shares[0], 10 / ax, 3)
        self.assertAlmostEqual(shares[1], 14 / ax, 3)
        self.assertAlmostEqual(mark, 22 / ax, 3)          # free + needed (12 GiB)
        self.click("Alpha")
        self.assertEqual(g.texts()[:3], ["6.4 GB", "freed of 12.9 GB needed", "Short by 6.4 GB"])
        self.assertEqual(g.pill.property('state'), 'warning')

    def test_recycle_bin_rows_free_nothing(self):
        rows = [self.row('binned', 40, why='recycle bin', pick=False),
                self.row('real', 6, pick=True)]
        rows[0]['trash'] = True
        self.answers.append(self.answer(rows=rows))
        self.win.room.open([{'path': '/games', 'short_by': self.GB, 'incoming': 0}])
        QApplication.processEvents()
        self.assertEqual(self.tile('binned').full, "Binned · 42.9 GB · played 1y ago · goes to "
                         "the Recycle Bin, frees space when emptied")
        self.assertEqual(self.tile('binned').pill.full, "Recycle Bin")
        self.assertIn("Binned goes to the Recycle Bin: it frees space only once the bin is "
                      "emptied", " ".join(lb.text() for lb in
                                          self.panel().findChildren(QLabel, "ModalSub")))
        self.click("Binned")
        self.assertEqual(self.panel().gauges['1'].big.text(), "6.4 GB")     # not 49.4
        self.assertEqual(self.m().primary.text(), "Remove 2 games · 6.4 GB")

    def test_chain_runs_one_at_a_time_and_stops_on_failure(self):
        self.open()
        self.click("Gamma")
        self.click("Remove 3 games")
        self.assertEqual([j.argv[-4:] for j in self.submitted],
                         [['--uninstall', 'alpha', '--yes', '--save-backup']])
        m = self.m()
        self.assertEqual(m.title.text(), "Making room")
        self.assertEqual(m.sub.text(), "Removing 1 of 3 · one game at a time")
        self.assertTrue(m.primary.isHidden())
        self.assertEqual(m.btn_cancel.text(), "Hide")
        self.assertEqual(list(self.tiles()), ['alpha', 'beta', 'gamma'])   # only those going
        a, b, c = (self.tile(s) for s in ('alpha', 'beta', 'gamma'))
        self.assertEqual((a.line.text(), a.pill.full, a.step[1]),
                         ("1 of 3", "Backing up saves", "Backing up saves then removing"))
        self.assertEqual(c.pill.full, "Waiting")
        self.assertEqual(self.panel().gauges['1'].pill.full, "0 of 3 done")
        self.finish('done')
        self.assertEqual([j.slug for j in self.submitted], ['alpha', 'beta'])
        self.assertEqual(m.sub.text(), "Removing 2 of 3 · one game at a time")
        self.assertEqual((a.line.text(), a.pill.full), ("Removed", "Freed"))
        self.assertEqual(b.pill.full, "Backing up saves")
        self.assertEqual(self.panel().gauges['1'].texts()[:3],
                         ["8.6 GB", "freed of 12.9 GB needed", "1 of 3 done"])
        self.finish('failed')
        self.assertEqual(len(self.submitted), 2)                # gamma never started
        self.assertEqual(m.title.text(), "Making room stopped")
        self.assertIn("Couldn't remove Beta: Failed (exit 1). Nothing else was removed. "
                      "Alpha was removed first.", self.said())
        self.assertEqual(m.primary.text(), "Show log")
        self.assertFalse(self.win.room.busy())
        self.assertEqual(len(self.calls), 1)                    # no recheck after a failure

    def test_a_pick_that_became_busy_stops_and_a_queued_one_is_adopted(self):
        from nexus.gui.jobs import Job
        self.open()
        # beta's uninstall was already asked for elsewhere: that job is the one
        argv = [*nx.CLI, '--uninstall', 'beta', '--yes', '--save-backup']
        theirs = Job(argv, "Uninstalling Beta", 'beta', 'task')
        with mock.patch.object(self.win.jobs, 'find',
                               lambda a: theirs if list(a) == argv else None):
            self.click("Remove 2 games")
            self.finish('done')                                 # alpha
            self.assertEqual(len(self.submitted), 1)            # beta not submitted again
            self.assertIs(self.win.room.job, theirs)
        # a fresh run: alpha starts playing before its turn
        self.win.room.job = None
        self.win.room.queue = []
        self.submitted.clear()
        self.m().cancel()
        self.open()
        self.win.game('alpha')['playing'] = True
        self.click("Remove 2 games")
        self.assertEqual(self.submitted, [])
        self.assertEqual(self.m().title.text(), "Making room stopped")
        self.assertIn("Alpha is in use now", self.said())

    def test_space_free_asks_and_does_not_start(self):
        then = mock.Mock()
        self.open(then=("Install now", then), title="Big Game")
        self.click("Remove 2 games")
        self.finish()
        self.answers.append(self.answer(free=25))               # gained 15 GiB of 10 short
        self.finish()
        m = self.m()
        self.assertEqual(m.title.text(), "Space is free · Install now")
        self.assertEqual(m.sub.text(), "26.8 GB free on /games now")
        self.assertIn("Removed Alpha, Beta. Their saves are backed up; snapshots are kept. "
                      "Big Game fits now.", self.said())
        self.assertEqual(m.card.width(), 440)                   # the standard modal
        self.assertIsNone(self.win.room.panel)
        then.assert_not_called()
        self.assertEqual((m.primary.text(), m.btn_cancel.text()), ("Install now", "Not now"))
        self.click("Install now")
        then.assert_called_once_with()
        self.assertFalse(m.isVisible())

    def test_closed_sheet_gets_a_toast_not_the_sheet_again(self):
        toast = self.toasts()
        then = mock.Mock()
        self.open(then=("Install now", then))
        self.click("Remove 2 games")
        self.click("Hide")                                      # the user goes elsewhere
        self.assertFalse(self.m().isVisible())
        self.finish()
        self.answers.append(self.answer(free=25))
        self.finish()
        self.assertFalse(self.m().isVisible())                  # not reopened
        text, kind, actions, _ms = toast.call_args[0]
        self.assertTrue(text.startswith("Space is free · Install now — Removed Alpha, Beta."))
        self.assertEqual([a[0] for a in actions], ["Install now"])
        then.assert_not_called()

    def test_still_short_says_so(self):
        self.open(then=("Install now", mock.Mock()))
        self.click("Remove 2 games")
        self.finish()
        self.answers.append(self.answer(free=14))               # gained 4 of 10
        self.finish()
        m = self.m()
        self.assertEqual(m.title.text(), "Still short by 6.4 GB")
        self.assertEqual(m.sub.text(), "on /games")
        self.assertEqual((m.primary.text(), m.btn_cancel.text()), ("Make room…", "Not now"))
        self.answers.append(self.answer(rows=[]))
        self.click("Make room…")
        self.assertEqual(self.calls[-1][1], f"/games={9 * self.GB}")   # 6 short + 3 margin
        self.assertIn("Nothing Nexus installed on /games can go.",
                      [lb.text() for lb in self.panel().findChildren(QLabel, "ModalText")])
        self.assertFalse(m.primary.isEnabled())

    def test_no_drive_says_so(self):
        toast = self.toasts()
        self.win.room.open([{'path': None, 'short_by': self.GB, 'incoming': 0}])
        self.assertEqual(toast.call_args[0][0], "Couldn't tell which drive that is.")
        self.assertEqual(self.calls, [])

    def test_a_recheck_without_the_drive_is_never_free(self):
        for gone in ({'drives': []}, None,
                     {'drives': [{**self.answer()['drives'][0], 'free': None}]}):
            then = mock.Mock()
            self.open(then=("Install now", then))
            self.click("Remove 2 games")
            self.finish()
            self.answers.append(gone)
            self.finish()
            self.assertEqual(self.m().title.text(), "Still short by 10.7 GB", gone)
            self.assertIn("Couldn't check the free space again", self.said())
            then.assert_not_called()

    def test_theatre_pad_reaches_remove(self):
        from PyQt6.QtCore import QEvent
        from PyQt6.QtGui import QKeyEvent
        w = self.win
        w.set_theatre(True)
        w.activateWindow()
        QApplication.processEvents()
        self.open(title="Big Game")
        m = w.theatre_modal
        self.assertTrue(m.isVisible())
        self.assertIs(self.win.room.panel.scale, m.scale)
        self.assertIs(QApplication.focusWidget(), self.tile('alpha'))
        for t in self.tiles().values():        # elided in Theatre's own (larger) type
            fm = t.pill.text.fontMetrics()
            self.assertLessEqual(fm.horizontalAdvance(t.pill.text.text()), t.pill.max_w, t.slug)
            self.assertEqual(t.pill.text.font().pixelSize(), int(round(11 * m.scale)))
        with mock.patch.object(w.hints, 'isVisible', return_value=True), \
                mock.patch.object(w.hints, 'show_hints') as shown:
            w._update_hints()
        self.assertEqual(shown.call_args[0][0], [('a', 'Untick'),
                                                 ('y', "Remove 2 games · 15.0 GB"),
                                                 ('b', "Not now")])

        def key(k):
            QApplication.sendEvent(QApplication.focusWidget(),
                                   QKeyEvent(QEvent.Type.KeyPress, k,
                                             Qt.KeyboardModifier.NoModifier))
            QApplication.processEvents()
        key(Qt.Key.Key_Right)                                  # D-pad: 2D over the tiles
        self.assertIs(QApplication.focusWidget(), self.tile('beta'))
        QTest.keyClick(QApplication.focusWidget(), Qt.Key.Key_Space)   # A: untick beta
        QApplication.processEvents()
        self.assertEqual(self.win.room.ticks, {'alpha'})
        for _ in range(8):
            if QApplication.focusWidget() is m.primary:
                break
            key(Qt.Key.Key_Down)
        if QApplication.focusWidget() is not m.primary:
            key(Qt.Key.Key_Right)
        self.assertIs(QApplication.focusWidget(), m.primary)
        self.assertEqual(m.primary.text(), "Remove 1 game · 8.6 GB")
        with mock.patch.object(w.hints, 'isVisible', return_value=True), \
                mock.patch.object(w.hints, 'show_hints') as shown:
            w._update_hints()                                  # on Remove: Y still says so
        self.assertEqual(shown.call_args[0][0], [('a', 'Select'),
                                                 ('y', "Remove 1 game · 8.6 GB"),
                                                 ('b', "Not now")])
        w._pad_action('search')                                # Y: Remove
        self.assertEqual([j.slug for j in self.submitted], ['alpha'])
        self.assertEqual(m.title.text(), "Making room")

    def test_forecast_row_and_disk_card_open_it(self):
        w = self.win
        dl = w.downloads
        w.go(w.DOWNLOADS)
        now = time.time()
        h = 'd' * 40
        rows = [{'hash': h, 'name': 'Big Game', 'title': 'Big Game', 'percent': 100.0,
                 'done': True, 'state': 'seeding', 'tracked': True, 'auto_install': True,
                 'size': 5 << 30, 'installed': False, 'path': '/dl/Big Game',
                 'original_bytes': 40 << 30, 'repack_bytes': 5 << 30,
                 'install_started': datetime.fromtimestamp(now - 100).isoformat(),
                 'install_failed': datetime.fromtimestamp(now - 50).isoformat(),
                 'install_failed_reason': 'disk'}]
        from nexus import pipeline
        cards = pipeline.cards(rows, {}, now, set(), drive_ids={'install': '7'})
        drives = pipeline.forecast(cards, [{'id': '7', 'mount': '/games', 'free': 10 << 30,
                                            'total': 100 << 30}])
        dl.set_data({**self._pipeline_data(rows, now), 'pipeline': cards, 'drives': drives})
        QApplication.processEvents()
        card = dl.cards[f'torrent:{h}']
        self.assertEqual(card.step.text(), "Not enough space to install")
        self.assertEqual(card.btns['room'].text(), "Make room…")
        room = dl.forecast.rows['7'][3]
        self.assertFalse(room.isHidden())
        with mock.patch.object(w.room, 'open') as opened, \
                mock.patch('pathlib.Path.is_dir', return_value=True):
            room.click()
            needs, then = opened.call_args[0]
            self.assertEqual(needs, [{'path': '/games', 'short_by': 30 << 30,
                                      'incoming': 40 << 30}])
            self.assertEqual(then()[0], "Install now")       # asked after the removals
            dl.data = {**dl.data, 'pipeline': []}
            self.assertIsNone(then())                       # no refusal left: no question
            dl.set_data({**self._pipeline_data(rows, now), 'pipeline': cards,
                         'drives': drives})
            card.btns['room'].click()
            needs, then = opened.call_args[0]
            self.assertEqual((needs[0]['path'], needs[0]['short_by'], then[0]),
                             ('/games', 30 << 30, "Install now"))
            with mock.patch.object(w, '_install_download') as inst:
                then[1]()
            self.assertEqual(inst.call_args[0][0]['hash'], h)

    def test_grab_sheet_offers_it(self):
        page = {'title': 'Test Game', 'repack_size': '10 GB', 'original_size': '30 GB',
                'size_bytes': 10 * 10**9, 'original_bytes': 30 * 10**9, 'magnets': 1,
                'client': 'transmission', 'dest': '/dl/x', 'free_bytes': 50 * 10**9,
                'dest_drive': '1', 'dest_mount': '/dl', 'install_dest': '/games/x',
                'install_free': 20 * 10**9, 'install_drive': '2', 'install_mount': '/games',
                'committed': {'2': 5 * 10**9}}
        item, match = {'title': 'Test Game', 'appid': 10}, {'slug': 'test-game'}
        self.win._grab_sheet(item, match, page, None)
        self.assertIn("Make room for it…", self.sheet_rows())
        with mock.patch.object(self.win.room, 'open') as opened:
            next(b for b in self.win.sheet.findChildren(QPushButton)
                 if b.objectName() == 'SheetRow' and b.full == "Make room for it…").click()
        needs, then = opened.call_args[0]
        self.assertEqual(needs, [{'path': '/games', 'short_by': 15 * 10**9,
                                  'incoming': 30 * 10**9}])
        self.assertEqual(then[0], "Get it now")
        # Room enough: no row.
        self.win._grab_sheet(item, match, {**page, 'install_free': 500 * 10**9}, None)
        self.assertNotIn("Make room for it…", self.sheet_rows())


def tearDownModule():
    if nx is not None:
        check_no_leaked_windows()


class MotionNav(unittest.TestCase):
    """A page change settles in (motion.settle_in, 2026-12-05; was the w-218
    ghost): the old page is gone at once, nothing is grabbed, nothing waits."""
    setUpClass = classmethod(Window.setUpClass.__func__)
    tearDownClass = classmethod(Window.tearDownClass.__func__)
    setUp = Window.setUp
    tearDown = Window.tearDown

    def ghosts(self):
        from nexus.gui import motion as motion_mod
        QApplication.sendPostedEvents(None, 52)         # DeferredDelete
        return (self.win.findChildren(motion_mod._Ghost)
                + self.win.findChildren(motion_mod._Cover))

    def test_go_focus_lands_at_once_with_fade(self):
        from nexus.gui import motion as motion_mod
        w = self.win
        w.go(w.HOME)
        with mock.patch.object(motion_mod, 'MOTION', True), \
                mock.patch.object(QWidget, 'grab', side_effect=AssertionError('grabbed')):
            w.go(w.LIBRARY)
            page = w.page_widget(w.LIBRARY)
            self.assertIs(w.stack.currentWidget(), page)
            (c,) = self.ghosts()
            self.assertIsInstance(c, motion_mod._Cover)
            self.assertIs(c.parentWidget(), w.stack)
            self.assertIsNot(QApplication.focusWidget(), c)
            w.go(w.LIBRARY)                              # same page: no new settle
            self.assertEqual(len(self.ghosts()), 1)
            c.finish()                                   # the page is back home
            self.assertEqual(page.geometry(), w.stack.rect())

    def test_go_without_motion_has_no_ghost(self):
        w = self.win
        w.go(w.HOME)
        w.go(w.LIBRARY)
        self.assertEqual(self.ghosts(), [])

    def test_theatre_skips_the_fade(self):
        from nexus.gui import motion as motion_mod
        w = self.win
        w._theatre = True
        self.addCleanup(setattr, w, '_theatre', False)
        with mock.patch.object(motion_mod, 'MOTION', True):
            w.go(w.LIBRARY)
        self.assertEqual(self.ghosts(), [])

    def test_no_graphics_effect_on_pages(self):
        w = self.win
        for i in range(w.stack.count()):
            self.assertIsNone(w.stack.widget(i).graphicsEffect())


class EventSync(unittest.TestCase):
    """Theme event kit F3: wearing an event Look sets theme.EVENT; changing a
    knob saves it and fans out without a restyle."""
    setUpClass = classmethod(Window.setUpClass.__func__)
    tearDownClass = classmethod(Window.tearDownClass.__func__)
    FIXTURE = os.path.join(os.path.dirname(__file__), 'fixtures', 'events')

    def setUp(self):
        from nexus import events as events_mod
        from nexus.gui import theme
        Window.setUp(self)
        self.theme = theme
        self.cat = events_mod.catalogue(self.FIXTURE)
        for name in ('THEMES', 'PRESETS', 'EVENT_LOOKS'):
            p = mock.patch.dict(getattr(theme, name))
            p.start()
            self.addCleanup(p.stop)
        theme.register_event_looks(self.cat)
        self.win._events_cat = self.cat
        self.win.prefs.events = events_mod.clean_events(None)
        self.addCleanup(lambda: theme.EVENT.update(key=None, knobs={}))

    tearDown = Window.tearDown

    def wear(self, look):
        ap = {**self.win.prefs.appearance, **self.theme.PRESETS[look][1]}
        self.win.set_appearance(ap, save=False)

    def test_wearing_festive_sets_event(self):
        w = self.win
        self.assertIsNone(self.theme.EVENT['key'])
        self.wear('poster-test')
        self.assertEqual(self.theme.EVENT['key'], 'showtime-test')
        self.assertEqual(self.theme.EVENT['knobs']['background'], 'grain')
        self.assertIs(self.theme.EVENT['knobs']['play_ticket'], True)
        self.wear('showroom-test')                         # the event's other Look
        self.assertEqual(self.theme.EVENT['key'], 'showtime-test')
        w.set_appearance({**w.prefs.appearance, 'theme': 'moon', 'accent': 'iris',
                          'partner': 'none', 'glow': 'subtle', 'corners': 'round',
                          'snow': False}, save=False)
        self.assertIsNone(self.theme.EVENT['key'])         # own look: off
        self.assertEqual(self.theme.EVENT['knobs']['background'], 'none')   # defaults

    def test_fonts_and_motion_tokens(self):
        self.assertEqual(self.theme.FONTS.display, self.theme.FONTS.ui)
        self.assertEqual((self.theme.MS['ticket'], self.theme.MS['record']), (220, 300))

    def test_set_event_knobs_saves_without_restyle(self):
        w = self.win
        self.wear('showroom-test')
        with mock.patch.object(w.restyler, 'restyle') as restyle, \
                mock.patch.object(w.prefs, 'save') as save, \
                mock.patch.object(w, 'set_appearance') as set_ap:
            w.set_event_knobs('showtime-test', {'background_strength': 'full', 'logo': 'default',
                                                'confetti': True, 'jp_accents': 'x'})
        restyle.assert_not_called()
        set_ap.assert_not_called()
        save.assert_called_once()
        saved = w.prefs.events['by_key']['showtime-test']['knobs']
        self.assertEqual(saved, {'background_strength': 'full', 'logo': 'default'})   # valid only
        self.assertEqual(self.theme.EVENT['knobs']['background_strength'], 'full')
        self.assertEqual(self.theme.EVENT['knobs']['logo'], 'default')
        self.assertIs(self.theme.EVENT['knobs']['jp_accents'], True)               # event's own

    def test_a_looks_own_knob_value_is_not_saved_as_a_choice(self):
        import dataclasses
        ev = self.cat[0]
        looks = tuple({**lk, 'knobs': {'logo': 'seal'} if lk['key'] == 'poster-test' else {}}
                      for lk in ev.looks)
        self.win._events_cat = (dataclasses.replace(ev, looks=looks), *self.cat[1:])
        logo = lambda: self.theme.EVENT['knobs']['logo']                      # noqa: E731
        saved = lambda: self.win.prefs.events['by_key'][ev.key]['knobs']      # noqa: E731
        self.wear('poster-test')
        self.assertEqual(logo(), 'seal')
        self.wear('showroom-test')
        self.assertEqual(logo(), 'vertical')
        self.win.set_event_knobs(ev.key, {'logo': 'default'})
        self.wear('poster-test')
        self.assertEqual((logo(), saved()), ('default', {'logo': 'default'}))
        self.win.set_event_knobs(ev.key, {'logo': 'seal'})       # what this Look has: no choice
        self.assertEqual((logo(), saved()), ('seal', {}))
        self.wear('showroom-test')
        self.assertEqual(logo(), 'vertical')

    def test_the_decades_row_comes_and_goes_with_its_knob(self):
        w = self.win
        w._events_cat[0].knobs['era_shelf'] = True
        with mock.patch.object(w, '_loaded', True), mock.patch.object(w, 'apply_filter') as again:
            self.wear('poster-test')
            self.assertTrue(w._prefs_view().eras)
            again.reset_mock()
            w.set_event_knobs('showtime-test', {'era_shelf': False})
            again.assert_called_once()
            self.assertFalse(w._prefs_view().eras)
            w.set_event_knobs('showtime-test', {'confetti': False})
            again.assert_called_once()                           # nothing to do for the Library

    def test_starting_with_the_look_worn(self):
        """The first sync runs while the window is still being built."""
        w = self.win
        w._events_cat[0].knobs['era_shelf'] = True
        loaded = w.__dict__.pop('_loaded')
        self.addCleanup(setattr, w, '_loaded', loaded)
        with mock.patch.object(w, 'apply_filter') as again:
            w.prefs.appearance = {**w.prefs.appearance, **self.theme.PRESETS['poster-test'][1]}
            w._sync_event()
        again.assert_not_called()
        self.assertTrue(w._prefs_view().eras)

    def test_theatre_strength_row_follows_the_background_step(self):
        """Background strength is greyed unless the background is a texture: a
        step on the sheet re-enables it in place (same row object, no rebuild)."""
        w = self.win
        self.wear('poster-test')
        w.set_theatre(True)
        w.theatre_settings.events_cat = self.cat
        w.open_theatre_settings()
        rows = w.theatre_settings.rows_by_key
        strength = rows['event.background_strength']
        self.assertEqual(self.theme.EVENT['knobs']['background'], 'grain')
        self.assertTrue(strength.isEnabled())
        w._theatre_setting('event.background', 'none')
        self.assertIs(rows['event.background_strength'], strength)
        self.assertFalse(strength.isEnabled())
        w._theatre_setting('event.background', 'grain')
        self.assertIs(rows['event.background_strength'], strength)
        self.assertTrue(strength.isEnabled())

    def test_ticket_buttons_follow_the_knob_live(self):
        from nexus.gui.ticket import TicketButton
        w = self.win
        self.wear('poster-test')
        tb = TicketButton("Play", game=lambda: {'playing': False})
        tb.setParent(w)
        self.assertEqual(tb.accessibleName(), "Play" if self.theme.EVENT['knobs'].get(
            'play_ticket') else "")
        w.set_event_knobs('showtime-test', {'play_ticket': False})
        self.assertEqual(tb.accessibleName(), "")
        self.assertFalse(tb._clock.isActive())
        w.set_event_knobs('showtime-test', {'play_ticket': True})
        self.assertEqual(tb.accessibleName(), "Play")


class MotionPlay(unittest.TestCase):
    """w-221: "Starting…" pulses the Play buttons and stops when it is over."""
    setUpClass = classmethod(Window.setUpClass.__func__)
    tearDownClass = classmethod(Window.tearDownClass.__func__)
    setUp = Window.setUp
    tearDown = Window.tearDown

    def pulses(self, *btns):
        from nexus.gui import motion as motion_mod
        return [b.findChild(motion_mod._Pulse) for b in btns]

    def active(self, *btns):
        return [p is not None and p.timer.isActive() for p in self.pulses(*btns)]

    def wanted(self, *btns):
        """Pulse asked for (Theatre is hidden here, so its timer rightly waits)."""
        return [p is not None and p._on for p in self.pulses(*btns)]

    def test_starting_pulses_and_stops_when_running(self):
        from nexus.gui import motion as motion_mod
        w = self.win
        td = w.theatre.details
        with mock.patch.object(motion_mod, 'MOTION', True):
            w.go(w.LIBRARY)
            w.selected = ['alpha']
            w._sync_selection()
            self.assertEqual(self.active(w.details.btn_play), [False])
            w._begin_launch(w.game('alpha'))             # Play pressed: Starting…
            self.assertEqual(self.active(w.details.btn_play), [True])
            td.set_play(w.game('alpha'))
            self.assertEqual(self.wanted(td.btn_play, td.band_play, td.rail_play), [True] * 3)
            w._apply_running({'alpha'})                  # it came up: Playing
            td.set_play(w.game('alpha'))
            self.assertEqual(self.wanted(w.details.btn_play, td.btn_play, td.band_play,
                                         td.rail_play), [False] * 4)
            w._apply_running(set())
            w._begin_launch(w.game('alpha'))
            self.assertEqual(self.active(w.details.btn_play), [True])
            w._launch_expired(['alpha'])                 # it never started
            self.assertEqual(self.active(w.details.btn_play), [False])

    def test_play_has_a_press_flash(self):
        w = self.win
        self.assertIsNotNone(w.details.btn_play.findChild(
            __import__('nexus.gui.motion', fromlist=['_Pulse'])._Pulse))


class TicketPlay(unittest.TestCase):
    """w-224: the Play buttons are tickets while the event's play_ticket knob is on."""
    setUpClass = classmethod(Window.setUpClass.__func__)
    tearDownClass = classmethod(Window.tearDownClass.__func__)
    setUp = Window.setUp
    tearDown = Window.tearDown

    def buttons(self):
        td = self.win.theatre.details
        hero = nx.HeroCarousel()
        self.addCleanup(hero.deleteLater)
        return [self.win.details.btn_play, td.btn_play, td.band_play, td.rail_play, hero.btn]

    def test_knob_turns_play_into_ticket(self):
        from nexus.gui.theme import EVENT
        from nexus.gui.ticket import TicketButton
        w = self.win
        w.go(w.LIBRARY)
        w.selected = ['alpha']
        w._sync_selection()
        for b in self.buttons():
            self.assertIsInstance(b, TicketButton)
            self.assertEqual(b.objectName(), "PlayBig")
            self.assertFalse(b.ticketed())
        with mock.patch.dict(EVENT['knobs'], {'play_ticket': True}):
            for b in self.buttons():
                self.assertTrue(b.ticketed())
                self.assertEqual(b.face().label, "Play")
                self.assertEqual(b.face().stub, "ADMIT ONE")
            b = w.details.btn_play
            w._begin_launch(w.game('alpha'))
            w._apply_running({'alpha'})
            QApplication.processEvents()
            self.assertEqual(b.face().label, "NOW PLAYING")
            self.assertEqual(b.accessibleName().split(',')[0], "Now playing")
