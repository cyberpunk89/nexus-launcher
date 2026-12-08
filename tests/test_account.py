"""The shared store account engine (w-227): token file, refresh timing,
owned cache, sign-out and status, driven through a small fake adapter (no
network). Every id, code and token here is made up."""

import tests.sandbox  # noqa: F401  (HOME -> a temp dir; before any nexus import)

import contextlib
import io
import json
import logging
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from nexus import net, paths
from nexus.sources import account
from tests.oskind import is_private

CODE = 'fake-CODE-7777'
ACCESS = 'fake-access-SECRET-1'
REFRESH = 'fake-refresh-SECRET-1'


class FakeError(Exception):
    def __init__(self, message, kind='network'):
        super().__init__(message)
        self.kind = kind


class Fake:
    """A whole store in a few lines: codes are 'fake-CODE-<n>', an account is
    whatever who() says, the owned list is whatever `games` holds."""
    name, label, error, REFRESH_EARLY = 'fakestore', 'Fakestore', FakeError, 300
    PROMPT, BAD_CODE = "Paste the Fakestore code: ", "That isn't a Fakestore code."

    def __init__(self, user='u1', games=None, fail=None):
        self.user, self.games, self.fail, self.calls = user, games or [], fail, []

    def auth_url(self):
        return 'https://fake.invalid/sign-in'

    def parse_code(self, text):
        text = (text or '').strip()
        return text if text.startswith('fake-CODE-') else None

    def _token(self, n):
        return {'access_token': f'{ACCESS}{n}', 'refresh_token': f'{REFRESH}{n}',
                'expires_at': time.time() + 3600, 'user_id': self.user}

    def exchange(self, code, get):
        self.calls.append(('exchange', code))
        if self.fail == 'exchange':
            raise FakeError("Fakestore sign-in failed (HTTP 400)", 'auth')
        return self._token('')

    def refresh(self, token, get):
        self.calls.append(('refresh', token['refresh_token']))
        if self.fail == 'refresh':
            raise FakeError("Renewing Fakestore sign-in failed (HTTP 401)", 'auth')
        return self._token('-new')

    def fetch_owned(self, access, get):
        self.calls.append(('owned', access))
        if self.fail in ('auth', 'network'):
            raise FakeError("Couldn't reach Fakestore", self.fail)
        return list(self.games)

    def who(self, token):
        return str(token.get('user_id') or '')


def no_net(*a, **kw):
    raise AssertionError('network')


class Home(unittest.TestCase):
    def setUp(self):
        tmp = Path(tempfile.mkdtemp(prefix='nexus-account-'))
        self.addCleanup(shutil.rmtree, tmp, True)
        for name, sub in (('CONFIG_DIR', 'config'), ('CACHE_DIR', 'cache')):
            p = mock.patch.object(paths, name, tmp / sub)
            p.start()
            self.addCleanup(p.stop)


GAMES = [{'id': '1', 'title': 'A'}, {'id': '2', 'title': 'B'}, {'id': '1', 'title': 'A'}]


class Engine(Home):
    def test_fake_store_signs_in_syncs_and_signs_out(self):
        a = Fake(games=GAMES)
        self.assertEqual(account.token_path('fakestore'),
                         paths.CONFIG_DIR / 'fakestore' / 'token.json')
        self.assertEqual(account.owned_path('fakestore'),
                         paths.CACHE_DIR / 'fakestore' / 'owned.json')
        self.assertEqual(account.status(a), {'signed_in': False, 'synced_at': None,
                                             'count': 0, 'error': None})
        # A bad paste is refused before any request.
        with self.assertRaises(FakeError) as cm:
            account.sign_in(a, 'hello', no_net)
        self.assertEqual((str(cm.exception), cm.exception.kind), (a.BAD_CODE, 'input'))
        self.assertEqual(a.calls, [])
        # Signing in keeps the adapter's token as is, 0600.
        self.assertEqual(account.sign_in(a, f' {CODE}\n', no_net),
                         {'signed_in': True, 'user_id': 'u1'})
        self.assertEqual(a.calls, [('exchange', CODE)])
        saved = json.loads(account.token_path('fakestore').read_text(encoding='utf-8'))
        self.assertEqual(saved['refresh_token'], REFRESH)
        self.assertTrue(is_private(account.token_path('fakestore')))
        # Sync: deduped by id, 0600, no refresh while the token is fresh.
        out = account.sync(a, no_net)
        self.assertEqual([g['id'] for g in out['games']], ['1', '2'])
        self.assertIsNone(out['error'])
        self.assertTrue(is_private(account.owned_path('fakestore')))
        self.assertEqual(a.calls[1:], [('owned', ACCESS)])
        st = account.status(a)
        self.assertEqual((st['signed_in'], st['count']), (True, 2))
        # A failed sync keeps the old games and records the error.
        a.fail = 'auth'
        out = account.sync(a, no_net)
        self.assertEqual(len(out['games']), 2)
        self.assertEqual(out['error']['kind'], 'auth')
        self.assertEqual(out['error']['message'], "Sign in to Fakestore again")
        a.fail = 'network'
        out = account.sync(a, no_net)
        self.assertEqual((len(out['games']), out['error']['kind']), (2, 'network'))
        self.assertEqual(account.owned_cache(a), json.loads(
            account.owned_path('fakestore').read_text(encoding='utf-8')))
        # The same account signing in again keeps the list; another drops it.
        a.fail = None
        account.sign_in(a, CODE, no_net)
        self.assertTrue(account.owned_path('fakestore').exists())
        account.sign_in(Fake(user='u2'), CODE, no_net)
        self.assertFalse(account.owned_path('fakestore').exists())
        # Sign out forgets both; twice is fine.
        account.sync(a, no_net)
        account.sign_out(a)
        account.sign_out(a)
        self.assertFalse(account.token_path('fakestore').exists())
        self.assertFalse(account.owned_path('fakestore').exists())
        self.assertFalse(account.status(a)['signed_in'])
        with self.assertRaises(FakeError) as cm:
            account.sync(a, no_net)
        self.assertEqual(cm.exception.kind, 'auth')

    def test_access_refreshes_early_and_refuses_an_expired_refresh_token(self):
        a = Fake()
        token = {'access_token': ACCESS, 'refresh_token': REFRESH, 'user_id': 'u1',
                 'expires_at': 5000.0 + a.REFRESH_EARLY + 1}
        net.write_private(account.token_path('fakestore'), token)
        with mock.patch.object(time, 'time', return_value=5000.0):
            self.assertEqual(account.access(a, no_net), ACCESS)       # still fresh
        self.assertEqual(a.calls, [])
        with mock.patch.object(time, 'time', return_value=5002.0):   # inside the early edge
            self.assertEqual(account.access(a, no_net), ACCESS + '-new')
        self.assertEqual(a.calls, [('refresh', REFRESH)])
        self.assertEqual(json.loads(account.token_path('fakestore').read_text())
                         ['refresh_token'], REFRESH + '-new')
        # A refresh token past its own expiry: sign in again, no request.
        net.write_private(account.token_path('fakestore'),
                          dict(token, expires_at=0, refresh_expires_at=4000.0))
        a.calls.clear()
        with mock.patch.object(time, 'time', return_value=5000.0), \
                self.assertRaises(FakeError) as cm:
            account.access(a, no_net)
        self.assertEqual((cm.exception.kind, a.calls), ('auth', []))
        account.sign_out(a)
        with self.assertRaises(FakeError) as cm:
            account.access(a, no_net)
        self.assertEqual(str(cm.exception), "Not signed in to Fakestore")

    def test_sign_out_during_a_refresh_stays_signed_out(self):
        """A refresh in flight must not write the token back after Sign out."""
        a = Fake()
        net.write_private(account.token_path('fakestore'),
                          {'access_token': ACCESS, 'refresh_token': REFRESH, 'expires_at': 0})
        inner = a.refresh

        def refresh(token, get):
            account.sign_out(a)                  # the user signs out meanwhile
            return inner(token, get)
        a.refresh = refresh
        with self.assertRaises(FakeError) as cm:
            account.access(a, no_net)
        self.assertEqual(cm.exception.kind, 'auth')
        self.assertFalse(account.token_path('fakestore').exists())

    def test_refresh_waits_for_another_process_and_uses_its_token(self):
        """Two processes renewing at once: the second waits for the lock and
        takes the token the first saved instead of refreshing again."""
        import threading
        from nexus import platform
        a = Fake()
        path = account.token_path('fakestore')
        net.write_private(path, {'access_token': ACCESS, 'refresh_token': REFRESH,
                                 'expires_at': 0})
        got = []
        with platform.file_lock(str(path) + '.lock'):
            t = threading.Thread(target=lambda: got.append(account.access(a, no_net)))
            t.start()
            t.join(0.3)
            self.assertTrue(t.is_alive())        # waiting for the lock
            net.write_private(path, {'access_token': ACCESS + '-other', 'expires_at':
                                     time.time() + 3600, 'refresh_token': REFRESH + '-other'})
        t.join(5)
        self.assertEqual((got, a.calls), ([ACCESS + '-other'], []))

    def test_unsavable_token_is_a_clean_error(self):
        a = Fake()
        with mock.patch.object(net, 'write_private', side_effect=PermissionError(13, 'denied')), \
                self.assertRaises(FakeError) as cm:
            account.sign_in(a, CODE, no_net)
        self.assertEqual((str(cm.exception), cm.exception.kind),
                         ("Couldn't save the Fakestore sign-in", 'save'))
        self.assertTrue(cm.exception.__suppress_context__)

    def test_answer_without_tokens_is_refused(self):
        a = Fake()
        a.exchange = lambda code, get: {'access_token': '', 'refresh_token': REFRESH}
        with self.assertRaises(FakeError) as cm:
            account.sign_in(a, CODE, no_net)
        self.assertEqual(cm.exception.kind, 'auth')
        self.assertFalse(account.token_path('fakestore').exists())


class Secrets(Home):
    def test_errors_and_logs_carry_no_secret(self):
        texts = []
        with self.assertLogs(level=logging.DEBUG) as logs:
            logging.getLogger('nexus').debug('start')
            a = Fake(games=GAMES)
            for fail in ('exchange', None):
                a.fail = fail
                with contextlib.suppress(FakeError):
                    account.sign_in(a, CODE, no_net)
            net.write_private(account.token_path('fakestore'),
                              {'access_token': ACCESS, 'refresh_token': REFRESH,
                               'expires_at': 0, 'user_id': 'u1'})
            for fail in ('refresh', 'auth', 'network'):
                a.fail = fail
                texts.append(json.dumps(account.sync(a, no_net)))
                texts.append(json.dumps(account.status(a)))
            with mock.patch.object(net, 'write_private', side_effect=OSError(28, 'full')):
                a.fail = None
                for call in (lambda: account.sign_in(a, CODE, no_net),
                             lambda: account.access(a, no_net),
                             lambda: account.sync(a, no_net)):
                    try:
                        call()
                    except FakeError as e:
                        texts.append(str(e))
                        self.assertTrue(e.__suppress_context__)
            net.write_private(account.token_path('fakestore'),
                              {'access_token': ACCESS, 'refresh_token': REFRESH,
                               'expires_at': 0, 'refresh_expires_at': 1, 'user_id': 'u1'})
            try:
                account.access(a, no_net)
            except FakeError as e:
                texts.append(str(e))
        texts += logs.output
        self.assertGreater(len(texts), 8)
        for text in texts:
            for secret in (CODE, ACCESS, REFRESH, '://', '?'):
                self.assertNotIn(secret, text)

    def test_leaky_adapter_errors_are_rebuilt_without_text(self):
        """An adapter that lets a NetError (URL and code in its text) or
        any other exception out: the engine raises the adapter's error,
        'network', `from None`, and keeps the text out of the cache too."""
        leak = f"https://fake.invalid/token?code={CODE}&refresh={REFRESH}: HTTP Error 500"

        def boom(*a, **kw):
            raise net.NetError(leak, 500)
        a = Fake(games=GAMES)
        a.exchange = boom
        with self.assertRaises(FakeError) as cm:
            account.sign_in(a, CODE, no_net)
        self.assertEqual((str(cm.exception), cm.exception.kind),
                         ("Fakestore request failed", 'network'))
        self.assertTrue(cm.exception.__suppress_context__)
        net.write_private(account.token_path('fakestore'),
                          {'access_token': ACCESS, 'refresh_token': REFRESH,
                           'expires_at': 0, 'user_id': 'u1'})
        a.refresh = lambda token, get: (_ for _ in ()).throw(KeyError(leak))
        with self.assertRaises(FakeError) as cm:
            account.access(a, no_net)
        self.assertEqual(str(cm.exception), "Fakestore request failed")
        a.refresh = Fake().refresh
        a.fetch_owned = boom
        out = account.sync(a, no_net)
        self.assertEqual(out['error']['kind'], 'network')
        text = json.dumps(out)
        # Through the CLI as well.
        from nexus.cli import stores
        self.enterContext(mock.patch.dict(stores.STORES, {'fakestore': a}))
        a.exchange = boom
        code, out1, err1 = Cli.run_cli(self, '--store-sign-in', 'fakestore', '--json',
                                       stdin=CODE)
        code2, out2, err2 = Cli.run_cli(self, '--store-sync', 'fakestore')
        self.assertEqual((code, code2), (1, 1))
        for t in (text, out1, err1, out2, err2):
            for secret in (CODE, REFRESH, ACCESS, '://', '?'):
                self.assertNotIn(secret, t)

    def test_engine_has_no_urls(self):
        source = Path(account.__file__).read_text(encoding='utf-8')
        self.assertNotIn('://', source)
        self.assertNotIn('http', source.lower())


class Cli(Home):
    """--store-* STORE: one table row per store, the code on stdin only."""

    def run_cli(self, *argv, stdin=''):
        from nexus.cli import entry
        out, err = io.StringIO(), io.StringIO()
        code = 0
        with mock.patch.object(sys, 'argv', ['nexus-cli', *argv]), \
                mock.patch.object(sys, 'stdin', stdin if not isinstance(stdin, str)
                                  else io.StringIO(stdin)), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), \
                mock.patch('signal.signal'), \
                mock.patch.object(entry, 'watch_gui_cancel', lambda: None):
            try:
                entry._main()
            except SystemExit as e:
                code = e.code or 0
        return code, out.getvalue(), err.getvalue()

    def test_store_flags_read_code_from_stdin(self):
        from nexus.cli import entry, stores
        a = Fake(games=GAMES)
        self.enterContext(mock.patch.dict(stores.STORES, {'fakestore': a}))
        flag = next(x for x in entry.build_parser()._actions
                    if '--store-sign-in' in x.option_strings)
        self.assertEqual(flag.nargs, None)                     # one value: the STORE
        self.assertIn('fakestore', flag.choices)
        self.assertIn('gog', flag.choices)
        # A code on argv isn't read (and argparse refuses the extra word).
        code, out, err = self.run_cli('--store-sign-in', 'fakestore', '--json', CODE)
        self.assertEqual((code, a.calls), (2, []))
        code, out, err = self.run_cli('--store-sign-in', 'nostore', '--json', stdin=CODE)
        self.assertEqual(code, 2)
        code, out, err = self.run_cli('--store-sign-in', 'fakestore', '--json',
                                      stdin=CODE + '\n')
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out), {'signed_in': True, 'user_id': 'u1'})
        code, out, err = self.run_cli('--store-sign-in', 'fakestore', '--json', stdin='nope')
        self.assertEqual((code, json.loads(out)['error']),
                         (2, {'kind': 'input', 'message': a.BAD_CODE}))
        # On a terminal the prompt is the adapter's, through getpass.
        tty = io.StringIO()
        tty.isatty = lambda: True
        with mock.patch('getpass.getpass', return_value=CODE) as ask:
            code, out, err = self.run_cli('--store-sign-in', 'fakestore', '--json', stdin=tty)
        self.assertEqual(code, 0, err)
        ask.assert_called_once_with(a.PROMPT)
        code, out, _ = self.run_cli('--store-sign-in-url', 'fakestore', '--json')
        self.assertEqual(json.loads(out), {'url': a.auth_url()})
        code, out, err = self.run_cli('--store-sync', 'fakestore', '--json')
        self.assertEqual((code, json.loads(out)['count']), (0, 2), err)
        code, out, _ = self.run_cli('--store-status', 'fakestore')
        self.assertTrue(out.startswith('Signed in to Fakestore: 2 games'), out)
        a.fail = 'auth'
        code, out, _ = self.run_cli('--store-sync', 'fakestore', '--json')
        self.assertEqual((code, json.loads(out)['error']['message']),
                         (1, "Sign in to Fakestore again"))
        code, out, _ = self.run_cli('--store-sign-out', 'fakestore', '--json')
        self.assertEqual((code, json.loads(out)), (0, {'signed_in': False}))
        self.assertFalse(account.token_path('fakestore').exists())
        for text in (out, err):
            for secret in (CODE, ACCESS, REFRESH):
                self.assertNotIn(secret, text)


if __name__ == '__main__':
    unittest.main()
