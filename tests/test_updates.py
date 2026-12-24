"""Tests for nexus/updates.py: the daily "newer release" check (HTTP mocked)."""

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
import tests.sandbox  # noqa: E402,F401  (HOME -> a temp dir; before any nexus import)
from nexus import features, net, updates  # noqa: E402
from tests.patching import patch_gui  # noqa: E402

PAGE = 'https://github.com/cyberpunk89/nexus-launcher/releases/tag/v9.1.0'
SETUP = 'https://github.com/cyberpunk89/nexus-launcher/releases/download/v9.1.0/nexus-launcher-Setup-9.1.0.exe'
RELEASE = json.dumps({'tag_name': 'v9.1.0', 'html_url': PAGE}).encode()
WITH_ASSETS = json.dumps({'tag_name': 'v9.1.0', 'html_url': PAGE, 'assets': [
    {'name': 'nexus-launcher-9.1.0-portable.zip',
     'browser_download_url': SETUP.replace('Setup-9.1.0.exe', '9.1.0-portable.zip')},
    {'name': 'nexus-launcher-Setup-9.1.0.exe', 'browser_download_url': SETUP}]}).encode()


def NOT_A_CLONE(root=None):
    """updates.git_copy in tests that aren't about it."""
    return {'ok': False, 'reason': "This copy isn't a git clone of Nexus."}


class Updates(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix='nexus-upd-'))
        self.addCleanup(__import__('shutil').rmtree, self.tmp, True)
        self.conf = self.tmp / 'config.toml'
        for name, val in (('CONFIG_PATH', self.conf), ('CACHE', self.tmp / 'update-check.json'),
                          ('git_copy', NOT_A_CLONE)):     # never git on the real checkout
            p = mock.patch.object(updates, name, val)
            p.start()
            self.addCleanup(p.stop)

    def token(self, t='ghp_secret'):
        self.conf.write_text(f'[updates]\ngithub_token = "{t}"\n')

    def test_parse(self):
        self.assertEqual(updates.parse('v1.2.3'), (1, 2, 3))
        self.assertEqual(updates.parse('0.10.0-rc1'), (0, 10, 0))
        self.assertEqual(updates.parse('nightly'), ())
        self.assertGreater(updates.parse('0.10.0'), updates.parse('0.9.9'))

    def test_no_token_asks_anonymously(self):
        """The repo is public: no token needed, and none is sent."""
        with mock.patch.object(net, 'get', return_value=RELEASE) as get:
            self.assertEqual(updates.available('0.3.0')['version'], '9.1.0')
        self.assertEqual(get.call_args.kwargs['headers'], {})

    def test_turned_off_no_request(self):
        with mock.patch.object(net, 'get') as get:
            self.conf.write_text('[updates]\ncheck = false\ngithub_token = "ghp_secret"\n')
            self.assertIsNone(updates.available('0.3.0'))
        get.assert_not_called()
        self.assertFalse(updates.CACHE.exists())

    def test_newer_release_found_with_token_sent(self):
        self.token()
        with mock.patch.object(net, 'get', return_value=RELEASE) as get:
            rel = updates.available('0.3.0')
        self.assertEqual(rel['version'], '9.1.0')
        self.assertTrue(rel['url'].endswith('/v9.1.0'))
        self.assertEqual(get.call_args.kwargs['headers'], {'Authorization': 'Bearer ghp_secret'})
        self.assertNotIn('ghp_secret', updates.CACHE.read_text())

    def test_same_or_older_shows_nothing(self):
        self.token()
        with mock.patch.object(net, 'get', return_value=RELEASE):
            self.assertIsNone(updates.available('9.1.0'))
            self.assertIsNone(updates.available('10.0.0'))

    def test_checked_once_a_day(self):
        self.token()
        with mock.patch.object(net, 'get', return_value=RELEASE) as get:
            updates.available('0.3.0')
            again = updates.available('0.3.0')
        self.assertEqual(get.call_count, 1)             # second answer came from the cache
        self.assertEqual(again['version'], '9.1.0')

    def test_failure_is_quiet_and_not_retried_at_once(self):
        self.token()
        with mock.patch.object(net, 'get', side_effect=net.NetError('offline', 401)) as get:
            self.assertIsNone(updates.available('0.3.0'))
            self.assertIsNone(updates.available('0.3.0'))
        self.assertEqual(get.call_count, 1)

    def test_garbage_response(self):
        self.token()
        with mock.patch.object(net, 'get', return_value=b'{"message": "Not Found"}'):
            self.assertIsNone(updates.available('0.3.0'))

    def test_non_https_link_refused(self):
        self.token()
        bad = json.dumps({'tag_name': 'v9.0.0', 'html_url': 'javascript:alert(1)'}).encode()
        with mock.patch.object(net, 'get', return_value=bad):
            self.assertIsNone(updates.available('0.3.0'))

    def test_force_skips_the_daily_cache(self):
        with mock.patch.object(net, 'get', return_value=RELEASE) as get:
            updates.available('0.3.0')
            updates.available('0.3.0')
            self.assertEqual(get.call_count, 1)
            self.assertEqual(updates.available('0.3.0', force=True)['version'], '9.1.0')
        self.assertEqual(get.call_count, 2)

    def test_forced_check_that_fails_says_so(self):
        """An old cached answer must not pass for a fresh one."""
        with mock.patch.object(net, 'get', return_value=RELEASE):
            self.assertEqual(updates.check('0.3.0')['state'], 'available')
        with mock.patch.object(net, 'get', side_effect=net.NetError('offline')):
            self.assertEqual(updates.check('0.3.0', force=True), {'state': 'failed'})
            self.assertEqual(updates.check('0.3.0')['state'], 'available')   # cache still serves

    def test_states_and_last_checked(self):
        self.assertIsNone(updates.last_checked())
        with mock.patch.object(net, 'get', return_value=RELEASE):
            self.assertEqual(updates.check('9.1.0'), {'state': 'current', 'version': '9.1.0'})
        self.assertIsNotNone(updates.last_checked())
        self.conf.write_text('[updates]\ncheck = false\n')
        self.assertEqual(updates.check('0.3.0', force=True), {'state': 'off'})

    def test_windows_links_the_installer_linux_the_release_page(self):
        with mock.patch.object(net, 'get', return_value=WITH_ASSETS):
            with mock.patch.object(features, 'FEATURES', features.WINDOWS):
                self.assertEqual(updates.available('0.3.0')['url'], SETUP)
            with mock.patch.object(features, 'FEATURES', features.ALL):
                self.assertEqual(updates.available('0.3.0')['url'], PAGE)

    def test_windows_without_an_installer_asset_falls_back_to_the_page(self):
        with mock.patch.object(net, 'get', return_value=RELEASE), \
                mock.patch.object(features, 'FEATURES', features.WINDOWS):
            self.assertEqual(updates.available('0.3.0')['url'], PAGE)

    def test_linux_available_carries_git_copy(self):
        copy = {'ok': True, 'reason': '', 'mode': 'tag', 'ref': 'v0.3.0', 'sha': 'a' * 40,
                'version': '0.3.0'}
        with mock.patch.object(net, 'get', return_value=RELEASE), \
                mock.patch.object(features, 'FEATURES', features.ALL), \
                mock.patch.object(updates, 'git_copy', return_value=copy) as git_copy:
            self.assertEqual(updates.check('0.3.0')['git'], copy)
            self.assertEqual(updates.available('0.3.0')['git'], copy)
            self.assertNotIn('git', updates.check('9.1.0'))      # nothing newer: no git asked
        self.assertEqual(git_copy.call_count, 2)

    def test_windows_check_has_no_git_and_never_runs_it(self):
        with mock.patch.object(net, 'get', return_value=WITH_ASSETS), \
                mock.patch.object(features, 'FEATURES', features.WINDOWS), \
                mock.patch.object(updates, 'git_copy') as git_copy:
            self.assertNotIn('git', updates.check('0.3.0'))
            self.assertEqual(set(updates.available('0.3.0')),
                             {'version', 'url', 'page', 'installer', 'sums'})
        git_copy.assert_not_called()

    def test_non_https_installer_ignored(self):
        bad = json.dumps({'tag_name': 'v9.1.0', 'html_url': PAGE, 'assets': [
            {'name': 'x-Setup-9.1.0.exe', 'browser_download_url': 'http://x.test/a.exe'}]}).encode()
        with mock.patch.object(net, 'get', return_value=bad), \
                mock.patch.object(features, 'FEATURES', features.WINDOWS):
            self.assertEqual(updates.available('0.3.0')['url'], PAGE)


@unittest.skipUnless(os.environ.get('QT_QPA_PLATFORM') == 'offscreen',
                     "GUI test: needs QT_QPA_PLATFORM=offscreen")
class Window(unittest.TestCase):
    def test_toast_links_the_release(self):
        from nexus.gui import window
        win = mock.Mock()
        win.updater.in_app = False                # Linux, a portable zip, a source checkout
        opened = []
        rel = {'version': '9.1.0', 'url': 'https://x.test/r'}
        with mock.patch.object(window.QDesktopServices, 'openUrl', opened.append):
            window.MainWindow._update_checked(win, rel, None)
            text, _kind, actions, _t = win.toast.call_args.args
            self.assertEqual(text, "Version 9.1.0 is available.")
            actions[0][1]()
        self.assertEqual(opened[0].toString(), 'https://x.test/r')
        win.updater.offer.assert_called_once_with(rel)    # Health's row stays after the toast
        win.toast.reset_mock()
        with patch_gui('in_thread') as in_thread:
            window.MainWindow._update_checked(win, None, None)
        win.toast.assert_not_called()
        self.assertIs(in_thread.call_args.args[0], updates.prune)   # an old download goes

    def test_toast_updates_in_place_on_the_installed_windows_edition(self):
        from nexus.gui import window
        win = mock.Mock()
        win.updater.in_app = True
        window.MainWindow._update_checked(win, {'version': '9.1.0', 'url': SETUP}, None)
        _text, _kind, actions, _t = win.toast.call_args.args
        self.assertEqual(actions[0][0], "Update")
        self.assertIs(actions[0][1], win.updater.act)       # no browser

    GIT_OK = {'ok': True, 'reason': '', 'mode': 'tag', 'ref': 'v0.5.6', 'sha': 'a' * 40,
              'version': '0.5.6'}
    GIT_NO = {'ok': False, 'reason': "This copy has local changes."}

    @mock.patch.object(features, 'FEATURES', features.ALL)
    def test_toast_says_update_to_version_on_a_clone(self):
        from nexus.gui import window
        win = mock.Mock()
        win.updater.in_app = False
        window.MainWindow._update_checked(win, {'version': '9.1.0', 'url': PAGE,
                                                'git': self.GIT_OK}, None)
        text, _kind, actions, _t = win.toast.call_args.args
        self.assertEqual(text, "Version 9.1.0 is available.")
        self.assertEqual(actions[0][0], "Update to 9.1.0")
        self.assertIs(actions[0][1], win.updater.act)       # no browser

    @mock.patch.object(features, 'FEATURES', features.ALL)
    def test_toast_gives_reason_and_link_otherwise(self):
        from nexus.gui import window
        win = mock.Mock()
        win.updater.in_app = False
        opened = []
        with mock.patch.object(window.QDesktopServices, 'openUrl', opened.append):
            window.MainWindow._update_checked(win, {'version': '9.1.0', 'url': PAGE,
                                                    'git': self.GIT_NO}, None)
            text, _kind, actions, _t = win.toast.call_args.args
            actions[0][1]()
        self.assertIn("This copy has local changes.", text)
        self.assertEqual(actions[0][0], "Release page")
        self.assertEqual(opened[0].toString(), PAGE)

    @mock.patch.object(features, 'FEATURES', features.ALL)
    def test_settings_row_update_to_and_go_back_row(self):
        found = []
        page = self.page({'state': 'available', 'version': '9.1.0', 'url': PAGE, 'page': PAGE,
                          'installer': '', 'sums': '', 'git': self.GIT_OK})
        page.update_found.connect(found.append)
        page.upd_btn.click()
        self.assertIn("Update is just above", page.upd_result.text())
        self.assertNotIn('href', page.upd_result.text())
        self.assertEqual(found[0]['git'], self.GIT_OK)
        page = self.page({'state': 'available', 'version': '9.1.0', 'url': PAGE,
                          'git': self.GIT_NO})
        page.upd_btn.click()
        self.assertIn("This copy has local changes.", page.upd_result.text())
        self.assertIn(f'href="{PAGE}"', page.upd_result.text())
        self.assertFalse(page.back_row.available)           # nothing to go back to
        prev = {'sha': 'c' * 40, 'ref': 'v0.5.5', 'version': '0.5.5'}
        with mock.patch.object(updates, 'go_back_offer', return_value=prev):
            page = self.page(None)
        self.assertTrue(page.back_row.available)
        self.assertIn("0.5.5", page.back_row.title.text())
        wanted = []
        page.go_back_wanted.connect(lambda: wanted.append(1))
        page.back_btn.click()
        self.assertEqual(wanted, [1])
        with mock.patch.object(updates, 'go_back_offer', return_value=prev), \
                mock.patch.object(features, 'FEATURES', features.WINDOWS):
            self.assertFalse(self.page(None).back_row.available)

    def page(self, result, calls=None):
        """A SettingsPage whose background work runs at once with `result`
        (or is only recorded in `calls`)."""
        import tests.test_gui_layout  # noqa: F401  (makes the QApplication)
        from nexus.gui import settings
        p = patch_gui('in_thread', (lambda fn, cb: calls.append((fn, cb))) if calls is not None
                      else (lambda fn, cb: cb(result, None)))
        p.start()
        self.addCleanup(p.stop)
        page = settings.SettingsPage()
        self.addCleanup(page.deleteLater)
        return page

    def test_settings_row_shows_version_and_result(self):
        from nexus import __version__
        with mock.patch.object(updates, 'last_checked', return_value=None):   # no check yet
            page = self.page({'state': 'available', 'version': '9.1.0', 'url': SETUP})
        self.assertIn(f"Nexus {__version__}", page.version_row.desc.text())
        self.assertIn("last checked never", page.version_row.desc.text())
        self.assertTrue(page.upd_result.isHidden())     # nothing to say before a check
        with mock.patch.object(updates, 'check', return_value={
                'state': 'available', 'version': '9.1.0', 'url': SETUP}) as check:
            page.upd_btn.click()
        check.assert_not_called()                       # runs inside the (faked) thread
        self.assertTrue(page.upd_btn.isEnabled())
        self.assertFalse(page.upd_result.isHidden())    # w-71: the answer used to stay hidden
        text = page.upd_result.text()
        self.assertIn("Nexus 9.1.0 is available", text)
        self.assertIn(f'href="{SETUP}"', text)

    def test_settings_row_other_results(self):
        for state, want in (('current', "up to date"), ('failed', "Couldn't check"),
                            ('off', "check = false")):
            page = self.page({'state': state, 'version': '0.3.1'})
            page.upd_btn.click()
            self.assertIn(want, page.upd_result.text())
            self.assertFalse(page.upd_result.isHidden())

    def test_settings_check_forces_and_shows_checking(self):
        from nexus.gui import settings
        calls = []
        page = self.page(None, calls)
        page.upd_btn.click()
        self.assertEqual(page.upd_result.text(), "Checking…")
        self.assertFalse(page.upd_result.isHidden())
        self.assertFalse(page.upd_btn.isEnabled())
        with mock.patch.object(settings.updates, 'check', return_value={'state': 'off'}) as check:
            calls[0][0]()
        check.assert_called_once_with(force=True)


SUMS_URL = SETUP.replace('nexus-launcher-Setup-9.1.0.exe', 'SHA256SUMS')
SETUP_BYTES = b'MZ fake installer'
GOOD_SUMS = (f"{'0' * 64}  nexus-launcher-9.1.0-portable.zip\n"
             f"{__import__('hashlib').sha256(SETUP_BYTES).hexdigest()}  "
             f"nexus-launcher-Setup-9.1.0.exe\n").encode()
FULL = json.dumps({'tag_name': 'v9.1.0', 'html_url': PAGE, 'assets': [
    {'name': 'nexus-launcher-Setup-9.1.0.exe', 'browser_download_url': SETUP},
    {'name': 'SHA256SUMS', 'browser_download_url': SUMS_URL}]}).encode()


class InApp(unittest.TestCase):
    """w-72: the installed Windows edition downloads its Setup, checks it
    against SHA256SUMS and runs it silently; the rest keep the link."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix='nexus-upd-'))
        self.addCleanup(__import__('shutil').rmtree, self.tmp, True)
        for name, val in (('CONFIG_PATH', self.tmp / 'config.toml'),
                          ('CACHE', self.tmp / 'update-check.json'),
                          ('DOWNLOADS', self.tmp / 'update'), ('git_copy', NOT_A_CLONE)):
            p = mock.patch.object(updates, name, val)
            p.start()
            self.addCleanup(p.stop)
        self.rel = {'version': '9.1.0', 'url': SETUP, 'page': PAGE, 'installer': SETUP,
                    'sums': SUMS_URL}

    def fake_download(self, body=SETUP_BYTES):
        def download(url, dest, progress=None, **kw):
            self.assertEqual(url, SETUP)
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(body)
            if progress:
                progress(len(body), len(body))
            return len(body)
        return download

    def test_release_assets_are_kept(self):
        with mock.patch.object(net, 'get', return_value=FULL), \
                mock.patch.object(features, 'FEATURES', features.WINDOWS):
            rel = updates.available('0.3.0')
        self.assertEqual(rel, {**self.rel})

    def test_an_answer_cached_before_sums_is_asked_again(self):
        updates.CACHE.write_text(json.dumps({'tag': 'v9.1.0', 'url': PAGE, 'installer': SETUP}))
        with mock.patch.object(net, 'get', return_value=FULL) as get:
            self.assertEqual(updates.available('0.3.0')['sums'], SUMS_URL)
        get.assert_called_once()

    def test_fetch_checks_the_download(self):
        got = []
        with mock.patch.object(net, 'get', return_value=GOOD_SUMS) as get, \
                mock.patch.object(net, 'download', side_effect=self.fake_download()):
            path, digest = updates.fetch(self.rel, lambda d, t: got.append((d, t)))
        self.assertEqual(get.call_args.args[0], SUMS_URL)
        self.assertEqual(path, updates.DOWNLOADS / 'nexus-launcher-Setup-9.1.0.exe')
        self.assertEqual(path.read_bytes(), SETUP_BYTES)
        self.assertEqual(digest, updates.sha256(path))
        self.assertEqual(got, [(len(SETUP_BYTES), len(SETUP_BYTES))])
        # A checked copy is used again, not downloaded twice.
        with mock.patch.object(net, 'get', return_value=GOOD_SUMS), \
                mock.patch.object(net, 'download') as download:
            self.assertEqual(updates.fetch(self.rel)[0], path)
        download.assert_not_called()

    def test_a_checksum_mismatch_is_refused_and_deleted(self):
        with mock.patch.object(net, 'get', return_value=GOOD_SUMS), \
                mock.patch.object(net, 'download', side_effect=self.fake_download(b'tampered')):
            with self.assertRaises(updates.UpdateError) as e:
                updates.fetch(self.rel)
        self.assertIn("doesn't match", str(e.exception))
        self.assertFalse((updates.DOWNLOADS / 'nexus-launcher-Setup-9.1.0.exe').exists())

    def test_no_sums_or_unlisted_installer_is_refused(self):
        with self.assertRaises(updates.UpdateError):
            updates.fetch({**self.rel, 'sums': ''})
        with mock.patch.object(net, 'get', return_value=b'%s  other.exe\n' % (b'a' * 64)), \
                mock.patch.object(net, 'download') as download:
            with self.assertRaises(updates.UpdateError) as e:
                updates.fetch(self.rel)
        self.assertIn("doesn't list", str(e.exception))
        download.assert_not_called()

    def test_older_downloads_go(self):
        updates.DOWNLOADS.mkdir()
        old = updates.DOWNLOADS / 'nexus-launcher-Setup-9.0.0.exe'
        old.write_bytes(b'old')
        with mock.patch.object(net, 'get', return_value=GOOD_SUMS), \
                mock.patch.object(net, 'download', side_effect=self.fake_download()):
            updates.fetch(self.rel)
        self.assertFalse(old.exists())
        updates.prune()
        self.assertEqual(list(updates.DOWNLOADS.iterdir()), [])

    def test_an_older_download_still_in_use_is_left_alone(self):
        # Windows refuses to delete a file that is open; it goes next time.
        updates.DOWNLOADS.mkdir()
        old = updates.DOWNLOADS / 'nexus-launcher-Setup-9.0.0.exe'
        old.write_bytes(b'old')
        locked = PermissionError(13, "in use")
        with mock.patch.object(net, 'get', return_value=GOOD_SUMS), \
                mock.patch.object(net, 'download', side_effect=self.fake_download()), \
                mock.patch.object(Path, 'unlink', side_effect=locked):
            path, _ = updates.fetch(self.rel)
            updates.prune()
        self.assertTrue(path.exists() and old.exists())

    def test_only_the_installed_windows_edition_updates_in_place(self):
        app = self.tmp / 'app'
        app.mkdir()
        exe = str(app / 'nexus-launcher.exe')
        with mock.patch.object(features, 'FEATURES', features.WINDOWS):
            self.assertFalse(updates.in_app(exe))           # portable zip: no uninstaller
            (app / 'unins000.exe').write_bytes(b'')
            self.assertTrue(updates.in_app(exe))
            self.assertFalse(updates.in_app())              # from source: not frozen
        with mock.patch.object(features, 'FEATURES', features.ALL):
            self.assertFalse(updates.in_app(exe))           # Linux

    def test_the_install_is_silent_and_relaunches(self):
        argv = updates.install_argv(self.tmp / 'x-Setup-9.1.0.exe')
        self.assertEqual(argv[0], str(self.tmp / 'x-Setup-9.1.0.exe'))
        for flag in ('/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART', '/RELAUNCH'):
            self.assertIn(flag, argv)
        self.assertTrue(any(a.startswith('/LOG=') for a in argv))

    def test_the_installer_relaunches_after_a_silent_update_only(self):
        iss = (REPO / 'packaging' / 'windows' / 'nexus.iss').read_text(encoding='utf-8')
        run = iss.split('[Run]', 1)[1].split('\n[', 1)[0]
        entries = [' '.join(e.split()) for e in run.replace('\\\n', ' ').splitlines()
                   if e.startswith('Filename:')]
        self.assertTrue(any('postinstall skipifsilent' in e for e in entries))   # the tick box
        relaunch = [e for e in entries if 'Check: Relaunch' in e]
        self.assertEqual(len(relaunch), 1)
        self.assertNotIn('skipifsilent', relaunch[0])
        self.assertNotIn('postinstall', relaunch[0])
        code = iss.split('function Relaunch: Boolean;', 1)[1].split('end;\n\n', 1)[0]
        self.assertIn('WizardSilent', code)
        self.assertIn("'/RELAUNCH'", code)

    def run_cli(self, rel, fetch):
        import contextlib
        import io
        from nexus.cli import entry
        out = io.StringIO()
        with mock.patch.object(updates, 'available', return_value=rel), \
                mock.patch.object(updates, 'fetch', side_effect=fetch), \
                contextlib.redirect_stdout(out), self.assertRaises(SystemExit) as ex:
            entry._cmd_update_fetch(None, None)
        return ex.exception.code, out.getvalue()

    def test_cli_fetch_says_ready(self):
        def fetch(rel, progress):
            progress(5, 10)
            progress(10, 10)
            return Path('/c/x-Setup-9.1.0.exe'), 'ab' * 32
        code, out = self.run_cli(self.rel, fetch)
        self.assertEqual(code, 0)
        self.assertIn('@nexus download {"done": 10, "total": 10}', out)
        ready = json.loads(out.split('@nexus update-ready ', 1)[1].splitlines()[0])
        self.assertEqual(ready, {'version': '9.1.0', 'path': str(Path('/c/x-Setup-9.1.0.exe')),
                                 'sha256': 'ab' * 32})

    def test_cli_fetch_refuses_a_bad_download(self):
        def fetch(rel, progress):
            raise updates.UpdateError("The download doesn't match the release's SHA256SUMS")
        code, out = self.run_cli(self.rel, fetch)
        self.assertEqual(code, 1)
        self.assertIn("[!] The download doesn't match", out)
        self.assertNotIn('update-ready', out)
        code, out = self.run_cli(None, fetch)
        self.assertEqual(code, 1)


@unittest.skipUnless(os.environ.get('QT_QPA_PLATFORM') == 'offscreen',
                     "GUI test: needs QT_QPA_PLATFORM=offscreen")
class UpdaterGui(unittest.TestCase):
    """The Updater behind Health's row and Settings' About (w-72)."""

    REL = {'version': '9.1.0', 'url': SETUP, 'page': PAGE, 'installer': SETUP, 'sums': SUMS_URL}

    def setUp(self):
        import tests.test_gui_layout  # noqa: F401  (makes the QApplication)
        from PyQt6.QtCore import QObject
        from nexus.gui import updater

        class Win(QObject):
            def __init__(self):
                super().__init__()
                self.jobs = mock.Mock()
                self.toast = mock.Mock()
                self.confirm = mock.Mock()
                self.quit_after_jobs = mock.Mock()
                self.reasons = []

            def _quit_reasons(self):
                return self.reasons
        self.updater_mod = updater
        self.win = Win()
        self.addCleanup(self.win.deleteLater)

    def make(self, in_app=True):
        with mock.patch.object(updates, 'in_app', return_value=in_app):
            u = self.updater_mod.Updater(self.win)
        u.offer(dict(self.REL))
        return u

    def finish(self, u, state, detail='', ready=None):
        job = u.job
        job.events = {'update-ready': ready} if ready else {}
        job.state, job.detail = state, detail
        u._fetched(0 if state == 'done' else 1)

    def test_update_downloads_then_restarts_into_the_silent_installer(self):
        u = self.make()
        self.assertEqual(u.view()['button'], "Update")
        u.act()
        job = self.win.jobs.submit.call_args.args[0]
        self.assertEqual(job.argv[-1], '--update-fetch')
        self.assertEqual(job.kind, 'tool')                  # never waits behind an install
        self.assertEqual(u.view()['button'], "Downloading…")
        self.assertFalse(u.view()['enabled'])
        job._parse('@nexus download {"done": 50, "total": 200}')
        self.assertEqual(u.view()['progress'], (250, 1000))
        self.assertIn("downloaded", u.view()['detail'])
        u.act()                                             # a second click does nothing
        self.assertEqual(self.win.jobs.submit.call_count, 1)
        self.finish(u, 'done', ready={'path': '/c/x-Setup-9.1.0.exe', 'sha256': 'ab'})
        self.assertEqual(u.view()['button'], "Restart to update")
        self.assertIn("ready", self.win.toast.call_args.args[0])
        with patch_gui('in_thread', lambda fn, cb: cb(True, None)), \
                mock.patch.object(self.updater_mod.platform, 'spawn_detached') as spawn:
            u.act()
        argv = spawn.call_args.args[0]
        self.assertEqual(argv[:2], ['/c/x-Setup-9.1.0.exe', '/VERYSILENT'])
        self.assertIn('/RELAUNCH', argv)
        self.win.quit_after_jobs.assert_called_once()

    def test_restart_asks_first_while_work_is_running(self):
        u = self.make()
        u.act()
        self.finish(u, 'done', ready={'path': '/c/x.exe', 'sha256': 'ab'})
        self.win.reasons = ["1 job(s) are still running"]
        u.act()
        self.assertEqual(self.win.confirm.call_args.args[2], "Update anyway")
        self.win.quit_after_jobs.assert_not_called()

    def test_a_download_that_changed_is_not_run(self):
        u = self.make()
        u.act()
        self.finish(u, 'done', ready={'path': '/c/x.exe', 'sha256': 'ab'})
        with patch_gui('in_thread', lambda fn, cb: cb(False, None)), \
                mock.patch.object(self.updater_mod.platform, 'spawn_detached') as spawn:
            u.act()
        spawn.assert_not_called()
        self.win.quit_after_jobs.assert_not_called()
        self.assertEqual(u.view()['button'], "Try again")

    def test_a_checksum_mismatch_says_so_and_can_be_tried_again(self):
        u = self.make()
        u.act()
        self.finish(u, 'failed', "[!] The download doesn't match the release's SHA256SUMS")
        view = u.view()
        self.assertEqual(view['button'], "Try again")
        self.assertTrue(view['detail'].startswith("The download doesn't match"))
        self.assertEqual(self.win.toast.call_args.args[1], 'error')
        u.act()
        self.assertEqual(self.win.jobs.submit.call_count, 2)

    def test_portable_and_linux_keep_the_link(self):
        opened = []
        u = self.make(in_app=False)
        self.assertEqual(u.view()['button'], "Installer")
        with mock.patch.object(self.updater_mod.QDesktopServices, 'openUrl', opened.append):
            u.act()
        self.assertEqual(opened[0].toString(), SETUP)
        self.win.jobs.submit.assert_not_called()
        u.rel['url'] = PAGE
        self.assertEqual(u.view()['button'], "Release page")

    GIT_OK = {'ok': True, 'reason': '', 'mode': 'tag', 'ref': 'v0.5.6', 'sha': 'a' * 40,
              'version': '0.5.6'}

    def git_updater(self, git):
        p = mock.patch.object(features, 'FEATURES', features.ALL)
        p.start()
        self.addCleanup(p.stop)
        with mock.patch.object(updates, 'in_app', return_value=False):
            u = self.updater_mod.Updater(self.win)
        u.offer({'version': '9.1.0', 'url': PAGE, 'page': PAGE, 'installer': '', 'sums': '',
                 'git': git})
        return u

    def prepared(self, u, state, detail='', ready=None):
        job = u.job
        job.events = {'update-ready': ready} if ready else {}
        job.state, job.detail = state, detail
        u._prepared(0 if state == 'done' else 1)

    def test_git_mode_asks_then_prepares_then_applies_and_quits(self):
        u = self.git_updater(self.GIT_OK)
        view = u.view()
        self.assertEqual(view['button'], "Update to 9.1.0")
        self.assertTrue(view['enabled'])
        self.win.reasons = ["1 job(s) are still running"]
        u.act()
        self.win.jobs.submit.assert_not_called()            # asks first
        title, _text, yes, on_yes = self.win.confirm.call_args.args[:4]
        self.assertEqual(yes, "Update anyway")
        on_yes()
        job = self.win.jobs.submit.call_args.args[0]
        self.assertEqual(job.argv[-1], '--update-prepare')
        self.assertEqual(job.kind, 'tool')
        self.assertFalse(u.view()['enabled'])
        u.act()                                             # a second click does nothing
        self.assertEqual(self.win.jobs.submit.call_count, 1)
        with mock.patch.object(self.updater_mod.platform, 'spawn_detached') as spawn:
            self.prepared(u, 'done', ready={'version': '9.1.0', 'sha': 'b' * 40, 'mode': 'tag'})
        argv = spawn.call_args.args[0]
        self.assertEqual(argv[-2:], ['--update-apply', 'b' * 40])
        self.assertEqual(argv[0], sys.executable)          # the same Python (a venv too)
        self.win.quit_after_jobs.assert_called_once()
        self.assertFalse(u.view()['enabled'])

    def test_git_mode_without_work_running_goes_straight_on(self):
        u = self.git_updater(self.GIT_OK)
        u.act()
        self.win.confirm.assert_not_called()
        self.assertEqual(self.win.jobs.submit.call_args.args[0].argv[-1], '--update-prepare')

    def test_git_prepare_failure_shows_reason(self):
        u = self.git_updater(self.GIT_OK)
        u.act()
        with mock.patch.object(self.updater_mod.platform, 'spawn_detached') as spawn:
            self.prepared(u, 'failed', "[!] Nexus 9.1.0 needs PyQt6 6.99 or newer")
        spawn.assert_not_called()
        self.win.quit_after_jobs.assert_not_called()
        view = u.view()
        self.assertEqual(view['button'], "Try again")
        self.assertTrue(view['detail'].startswith("Nexus 9.1.0 needs PyQt6"))
        self.assertEqual(self.win.toast.call_args.args[1], 'error')

    def test_link_mode_shows_reason_and_release_page(self):
        u = self.git_updater({'ok': False, 'reason': "This copy has local changes."})
        view = u.view()
        self.assertEqual(view['button'], "Release page")
        self.assertIn("This copy has local changes.", view['detail'])
        opened = []
        with mock.patch.object(self.updater_mod.QDesktopServices, 'openUrl', opened.append):
            u.act()
        self.assertEqual(opened[0].toString(), PAGE)
        self.win.jobs.submit.assert_not_called()

    def test_go_back_asks_then_applies_the_previous_commit(self):
        u = self.git_updater(self.GIT_OK)
        prev = {'sha': 'c' * 40, 'ref': 'v0.5.5', 'version': '0.5.5'}
        with mock.patch.object(updates, 'go_back_offer', return_value=prev):
            u.go_back()
        title, _text, yes, on_yes = self.win.confirm.call_args.args[:4]
        self.assertIn("0.5.5", title)
        with mock.patch.object(self.updater_mod.platform, 'spawn_detached') as spawn:
            on_yes()
        self.assertEqual(spawn.call_args.args[0][-2:], ['--update-apply', 'c' * 40])
        self.win.quit_after_jobs.assert_called_once()

    def test_windows_installer_path_unchanged(self):
        with mock.patch.object(features, 'FEATURES', features.WINDOWS):
            u = self.make(in_app=True)
            u.offer({**self.REL, 'version': '9.2.0', 'git': self.GIT_OK})   # ignored there
            self.assertEqual(u.view()['button'], "Update")
            u.act()
        self.assertEqual(self.win.jobs.submit.call_args.args[0].argv[-1], '--update-fetch')

    def test_nothing_newer_shows_nothing(self):
        with mock.patch.object(updates, 'in_app', return_value=True):
            u = self.updater_mod.Updater(self.win)
        u.offer(None)
        self.assertIsNone(u.view())

    def test_health_row_appears_and_counts_until_installed(self):
        from nexus.gui import system
        h = system.HealthPage()
        self.addCleanup(h.deleteLater)
        counts = []
        h.counts.connect(lambda p, f: counts.append((p, f)))
        h.checks = [{'group': 'Requirements', 'status': 'warn', 'title': 'Long paths',
                     'detail': '', 'fix': '', 'actions': []}]
        h._render()
        self.assertTrue(h.update_card.isHidden())
        self.assertEqual(counts[-1], (1, 0))
        u = self.make()
        h.show_update(u.view())
        self.assertFalse(h.update_card.isHidden())
        self.assertEqual(h.update_title.text(), "Nexus 9.1.0 is available")
        self.assertEqual(h.update_btn.text(), "Update")
        self.assertEqual(counts[-1], (2, 0))
        h._render()                                         # a re-check keeps it
        self.assertFalse(h.update_card.isHidden())
        self.assertEqual(counts[-1], (2, 0))
        wanted = []
        h.update_wanted.connect(lambda: wanted.append(1))
        h.update_btn.click()
        self.assertEqual(wanted, [1])
        u.act()
        u.job._parse('@nexus download {"done": 1, "total": 4}')
        h.show_update(u.view())
        self.assertFalse(h.update_bar.isHidden())
        self.assertFalse(h.update_btn.isEnabled())
        h.show_update(None)                                 # installed: gone
        self.assertTrue(h.update_card.isHidden())
        self.assertEqual(counts[-1], (1, 0))

    def test_settings_update_button_follows_the_updater(self):
        from nexus.gui import settings
        page = settings.SettingsPage()
        self.addCleanup(page.deleteLater)
        self.assertTrue(page.update_row.isHidden())
        self.assertFalse(page.update_row.available)
        u = self.make()
        page.show_update(u.view())
        self.assertTrue(page.update_row.available)
        self.assertFalse(page.update_row.isHidden())
        self.assertEqual(page.update_btn.text(), "Update")
        self.assertFalse(page.update_row.desc.isHidden())
        wanted = []
        page.update_wanted.connect(lambda: wanted.append(1))
        page.update_btn.click()
        self.assertEqual(wanted, [1])
        u.act()
        self.finish(u, 'done', ready={'path': '/c/x.exe', 'sha256': 'ab'})
        page.show_update(u.view())
        self.assertEqual(page.update_btn.text(), "Restart to update")
        page.show_update(None)
        self.assertTrue(page.update_row.isHidden())

    def test_settings_check_hands_what_it_found_to_the_updater(self):
        from nexus.gui import settings
        found = []
        with patch_gui('in_thread', lambda fn, cb: cb({'state': 'available', **self.REL}, None)):
            page = settings.SettingsPage()
            self.addCleanup(page.deleteLater)
            page.update_found.connect(found.append)
            with mock.patch.object(settings.updates, 'in_app', return_value=True):
                page.upd_btn.click()
        self.assertEqual(found, [self.REL])
        self.assertIn("Update is just above", page.upd_result.text())
        self.assertNotIn('href', page.upd_result.text())     # no browser on the installed copy


class WhatsNew(unittest.TestCase):
    """The short notes shown once after an update (w-28)."""

    def notes(self, data):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        f = Path(d.name) / 'whats_new.json'
        f.write_text(data if isinstance(data, str) else json.dumps(data))
        p = mock.patch.object(updates, 'NOTES', f)
        p.start()
        self.addCleanup(p.stop)

    def test_bundled_file_is_valid(self):
        data = json.loads(updates.NOTES.read_text(encoding='utf-8'))
        self.assertIsInstance(data, dict)
        from nexus.icons import ICONS
        for ver, notes in data.items():
            self.assertTrue(updates.parse(ver), ver)
            self.assertTrue(notes, ver)
            for n in notes:
                if isinstance(n, str):
                    continue
                self.assertTrue(n.get('text'), (ver, n))
                self.assertLessEqual(len(n['text']), updates.NOTE_LEN, (ver, n))
                self.assertLessEqual(len(n.get('title', '')), updates.TITLE_LEN, (ver, n))
                self.assertIn(n.get('icon', 'news'), ICONS, (ver, n))
                self.assertIn(n.get('kind', 'new'), updates.KINDS, (ver, n))
                self.assertIn(n.get('platform', 'linux'), ('linux', 'windows'), (ver, n))
            for here in ('linux', 'windows'):                # nothing cut off on either
                shown = [n for n in notes if isinstance(n, str) or n.get('platform', here) == here]
                self.assertLessEqual(len(shown), updates.NOTES_MAX, (ver, here))

    def test_lines_are_short_plain_and_capped(self):
        self.notes({'1.2.0': ["  Faster   start ", "", 7, "x" * 300, *[f"n{i}" for i in range(9)]]})
        got = updates.whats_new('1.2.0')
        self.assertEqual(got[0], {'text': "Faster start", 'title': '', 'icon': None, 'kind': None})
        self.assertEqual(len(got[1]['text']), updates.NOTE_LEN)
        self.assertTrue(got[1]['text'].endswith('…'))
        self.assertEqual(len(got), updates.NOTES_MAX)
        self.assertEqual(updates.whats_new('9.9.9'), [])

    def test_cards_keep_known_icons_and_kinds_only(self):
        self.notes({'1.2.0': [
            {'kind': 'new', 'icon': 'news', 'title': "  Pick   sites ", 'text': "Ten of them."},
            {'kind': 'shiny', 'icon': 'no-such-icon', 'title': "t" * 99, 'text': "Odd one."},
            {'kind': 'fixed', 'title': "No text"},
            "A plain line"]})
        got = updates.whats_new('1.2.0')
        self.assertEqual(got[0], {'text': "Ten of them.", 'title': "Pick sites",
                                  'icon': 'news', 'kind': 'new'})
        self.assertEqual((got[1]['icon'], got[1]['kind']), (None, None))
        self.assertEqual(len(got[1]['title']), updates.TITLE_LEN)
        self.assertEqual(got[2], {'text': "A plain line", 'title': '', 'icon': None, 'kind': None})
        self.assertEqual(len(got), 3)                         # the one without text is dropped

    def test_platform_entries_show_on_their_platform_only(self):
        self.notes({'1.2.0': [{'text': "Both"}, {'text': "Linux", 'platform': 'linux'},
                              {'text': "Windows", 'platform': 'windows'},
                              {'text': "Mac", 'platform': 'mac'}]})
        texts = lambda: [n['text'] for n in updates.whats_new('1.2.0')]   # noqa: E731
        with mock.patch.object(features, 'FEATURES', features.ALL):
            self.assertEqual(texts(), ["Both", "Linux"])
        with mock.patch.object(features, 'FEATURES', features.WINDOWS):
            self.assertEqual(texts(), ["Both", "Windows"])

    def test_platform_filter_runs_before_the_cap(self):
        self.notes({'1.2.0': [*({'text': f"w{i}", 'platform': 'windows'} for i in range(8)),
                              {'text': "linux one", 'platform': 'linux'}]})
        with mock.patch.object(features, 'FEATURES', features.ALL):
            self.assertEqual([n['text'] for n in updates.whats_new('1.2.0')], ["linux one"])

    def test_missing_or_broken_file_means_no_notes(self):
        for bad in ('not json', '[1, 2]'):
            self.notes(bad)
            self.assertEqual(updates.whats_new('1.2.0'), [])

    def test_shown_on_the_first_start_of_a_newer_version_only(self):
        S = updates.show_whats_new
        self.assertTrue(S('0.4.0', '0.4.1', True))
        self.assertFalse(S('0.4.1', '0.4.1', True))
        self.assertFalse(S('0.5.0', '0.4.1', True))          # went back a version
        self.assertTrue(S(None, '0.4.1', True))              # updated from before this
        self.assertFalse(S(None, '0.4.1', False))            # a fresh install
        self.assertFalse(S('junk', '0.4.1', True))

    def test_window_remembers_the_version_and_shows_the_sheet_once(self):
        from nexus.gui import window
        win = mock.Mock(_first_run=False)
        win.prefs.last_seen_version = '0.0.1'
        shots = []
        with mock.patch.object(window.updates, 'whats_new', return_value=[{'text': "A"}]), \
                mock.patch.dict(os.environ, {'NEXUS_NO_SETUP': ''}), \
                mock.patch.object(window.QTimer, 'singleShot', lambda _ms, fn: shots.append(fn)):
            window.MainWindow._note_version(win, True)
            self.assertEqual(win.prefs.last_seen_version, window.__version__)
            win.prefs.save.assert_called_once()
            self.assertEqual(len(shots), 1)
            window.MainWindow._note_version(win, True)        # same version again: nothing
            self.assertEqual(len(shots), 1)
            win.prefs.last_seen_version = None                # fresh install
            window.MainWindow._note_version(win, False)
            self.assertEqual(len(shots), 1)

    def test_rolled_back_start_toasts_once(self):
        from nexus.gui import window
        win = mock.Mock()
        with patch_gui('in_thread') as in_thread, \
                mock.patch.object(features, 'FEATURES', features.ALL):
            window.MainWindow._check_outcome(win)
        fn, cb = in_thread.call_args.args
        self.assertIs(fn, updates.take_outcome)
        st = {'outcome': 'rolled-back', 'message': "its window exited with code 1",
              'previous': {'version': '0.5.6'}, 'current': {'version': '0.5.7'}}
        window.MainWindow._update_outcome(win, st, None)
        text, kind = win.toast.call_args.args[:2]
        self.assertEqual(kind, 'error')
        for part in ("0.5.7", "0.5.6", "exited with code 1"):
            self.assertIn(part, text)
        win.toast.reset_mock()
        window.MainWindow._update_outcome(win, None, None)          # taken already: nothing
        window.MainWindow._update_outcome(win, {**st, 'outcome': 'updated'}, None)  # What's new
        win.toast.assert_not_called()
        window.MainWindow._update_outcome(win, {**st, 'outcome': 'failed',
                                                'message': "Nexus didn't close."}, None)
        self.assertIn("Nexus didn't close.", win.toast.call_args.args[0])
        window.MainWindow._update_outcome(win, {**st, 'outcome': 'went-back',
                                                'current': {'version': '0.5.5'}}, None)
        self.assertIn("0.5.5", win.toast.call_args.args[0])
        with patch_gui('in_thread') as in_thread, \
                mock.patch.object(features, 'FEATURES', features.WINDOWS):
            window.MainWindow._check_outcome(win)
        in_thread.assert_not_called()

    def test_sheet_lists_the_notes_and_links_the_release(self):
        from nexus.gui import window
        win = mock.Mock()
        opened = []
        notes = [{'text': "One"}, {'text': "Two"}]
        with mock.patch.object(window.updates, 'whats_new', return_value=notes), \
                mock.patch.object(window.QDesktopServices, 'openUrl', opened.append):
            window.MainWindow.show_whats_new(win)
            title, entries, items = win.sheet.notes.call_args.args
            self.assertIn(window.__version__, title)
            self.assertEqual(entries, notes)
            self.assertTrue(win.sheet.notes.call_args.kwargs['empty'])
            self.assertEqual([i[0] for i in items], ["Got it", "Full release notes"])
            items[1][2]()
        self.assertTrue(opened[0].toString().endswith(f"/releases/tag/v{window.__version__}"))


# ---- w-168: one-click update of a Linux git clone ----

GIT_ENV = {'GIT_CONFIG_GLOBAL': '/dev/null', 'GIT_CONFIG_NOSYSTEM': '1',
           'GIT_AUTHOR_NAME': 'Test', 'GIT_AUTHOR_EMAIL': 'test@example.invalid',
           'GIT_COMMITTER_NAME': 'Test', 'GIT_COMMITTER_EMAIL': 'test@example.invalid',
           'GIT_TERMINAL_PROMPT': '0'}
PYPROJECT = '[project]\nname = "nexus-launcher"\nrequires-python = ">={py}"\n' \
            'dependencies = [{deps}]\n'


@unittest.skipUnless(__import__('shutil').which('git'), "needs git")
class GitFixture(unittest.TestCase):
    """A temp bare repo standing in for the public one, with releases
    v0.5.6 and v0.5.7 of a stub Nexus (enough for the import probe), and a
    temp clone of it at v0.5.6. No network, no global git config, never the
    real repo."""

    def setUp(self):
        import shutil
        import subprocess
        self.tmp = Path(tempfile.mkdtemp(prefix='nexus-git-'))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        p = mock.patch.dict(os.environ, GIT_ENV)
        p.start()
        self.addCleanup(p.stop)
        self.run_ = lambda cwd, *a: subprocess.run(['git', '-C', str(cwd), *a], check=True,
                                                   capture_output=True, text=True).stdout.strip()
        src = self.tmp / 'src'
        src.mkdir()
        self.run_(src, 'init', '-q', '-b', 'main')
        for version in ('0.5.6', '0.5.7'):
            self.release(src, version)
        self.bare = self.tmp / 'nexus-launcher.git'
        subprocess.run(['git', 'clone', '-q', '--bare', str(src), str(self.bare)], check=True,
                       capture_output=True)
        self.src = src
        self.clone = self.tmp / 'clone'
        subprocess.run(['git', 'clone', '-q', str(self.bare), str(self.clone)], check=True,
                       capture_output=True)
        self.run_(self.clone, 'checkout', '-q', '--detach', 'v0.5.6')
        for name, val in (('REMOTES', (str(self.bare),)),
                          ('STATE', self.tmp / 'update-git.json'),
                          ('GIT_LOG', self.tmp / 'update-git.log')):
            p = mock.patch.object(updates, name, val)
            p.start()
            self.addCleanup(p.stop)

    def release(self, repo, version, tag=True, qt='6.0', window='', py='3.8', deps=None):
        """A commit of the stub Nexus at `version` (tagged v<version>)."""
        files = {'nexus/__init__.py': f'__version__ = "{version}"\n',
                 'nexus/cli/__init__.py': '', 'nexus/gui/__init__.py': '',
                 'nexus/gui/window.py': window, 'bin/nexus': '',
                 'pyproject.toml': PYPROJECT.format(py=py, deps=deps or f'"PyQt6>={qt}"')}
        for name, text in files.items():
            (repo / name).parent.mkdir(parents=True, exist_ok=True)
            (repo / name).write_text(text)
        self.run_(repo, 'add', '-A')
        self.run_(repo, 'commit', '-q', '-m', f'Nexus {version}')
        if tag:
            self.run_(repo, 'tag', f'v{version}')
        return self.run_(repo, 'rev-parse', 'HEAD')

    def publish(self, version, **kw):
        """A newer release pushed to the bare repo."""
        sha = self.release(self.src, version, **kw)
        self.run_(self.src, 'push', '-q', '--tags', str(self.bare), 'main')
        return sha

    def head(self):
        return self.run_(self.clone, 'rev-parse', 'HEAD')

    def version(self):
        return (self.clone / 'nexus/__init__.py').read_text().split('"')[1]


class GitCopy(GitFixture):
    def test_clean_tag_clone_can_update(self):
        c = updates.git_copy(self.clone)
        self.assertTrue(c['ok'], c)
        self.assertEqual((c['mode'], c['ref'], c['version']), ('tag', 'v0.5.6', '0.5.6'))
        self.assertEqual(c['sha'], self.head())
        self.assertEqual(c['reason'], '')

    def refused(self, why, root=None):
        c = updates.git_copy(root or self.clone)
        self.assertFalse(c['ok'], c)
        self.assertIn(why, c['reason'])
        return c

    def test_dirty(self):
        (self.clone / 'nexus/__init__.py').write_text('__version__ = "9.9.9"\n')
        self.refused("local changes")

    def test_untracked_files_dont_block(self):
        (self.clone / 'venv').mkdir()                      # a venv or stray file in the clone
        (self.clone / 'venv' / 'notes.txt').write_text('mine')
        self.assertTrue(updates.git_copy(self.clone)['ok'])

    def test_main_without_origin_main_says_so(self):
        self.run_(self.clone, 'checkout', '-q', 'main')
        self.run_(self.clone, 'update-ref', '-d', 'refs/remotes/origin/main')
        c = self.refused("no origin/main")
        self.assertNotIn("not on origin/main", c['reason'])

    def test_no_git(self):
        with mock.patch.object(updates.shutil, 'which', return_value=None):
            self.refused("git isn't installed")

    def test_not_a_clone(self):
        plain = self.tmp / 'tarball'
        (plain / 'nexus').mkdir(parents=True)
        self.refused("isn't a git clone", plain)

    def test_wrong_remote(self):
        self.run_(self.clone, 'remote', 'set-url', 'origin', 'https://example.invalid/fork.git')
        self.refused("isn't the nexus-launcher repo")

    def test_other_branch(self):
        self.run_(self.clone, 'checkout', '-q', '-b', 'mine')
        self.refused("branch mine")

    def test_not_on_a_tag(self):
        self.run_(self.clone, 'checkout', '-q', '--detach', 'v0.5.7~1')
        self.run_(self.clone, 'tag', '-d', 'v0.5.6')
        self.refused("release tag")

    def test_dev_profile(self):
        with mock.patch.object(updates.platform, 'PROFILE', 'dev'):
            self.refused("dev copy")

    def test_main_ahead_of_origin(self):
        self.run_(self.clone, 'checkout', '-q', 'main')
        c = updates.git_copy(self.clone)
        self.assertTrue(c['ok'], c)
        self.assertEqual((c['mode'], c['ref'], c['version']), ('main', 'main', '0.5.7'))
        self.release(self.clone, '0.5.8', tag=False)
        self.refused("not on origin/main")

    def test_remote_forms_match(self):
        for url in ('https://github.com/cyberpunk89/nexus-launcher',
                    'https://github.com/cyberpunk89/nexus-launcher.git/',
                    'git@github.com:cyberpunk89/nexus-launcher.git',
                    'ssh://git@github.com/cyberpunk89/nexus-launcher'):
            self.assertTrue(updates._our_remote(url, updates.DEFAULT_REMOTES), url)
        self.assertFalse(updates._our_remote('https://github.com/someone/nexus-launcher',
                                             updates.DEFAULT_REMOTES))


class GitTarget(GitFixture):
    def test_target_is_the_release_tag(self):
        sha = self.publish('0.5.8')                    # after the clone: only a fetch sees it
        t = updates.git_target(updates.git_copy(self.clone), {'version': '0.5.8'}, self.clone)
        self.assertEqual(t, {'sha': sha, 'ref': 'v0.5.8', 'version': '0.5.8'})
        self.assertEqual(self.version(), '0.5.6')       # nothing switched yet

    def test_main_fast_forwards_to_origin_main(self):
        self.run_(self.clone, 'checkout', '-q', 'main')
        sha = self.publish('0.5.8')
        t = updates.git_target(updates.git_copy(self.clone), {'version': '0.5.8'}, self.clone)
        self.assertEqual(t, {'sha': sha, 'ref': 'main', 'version': '0.5.8'})
        self.assertEqual(self.version(), '0.5.7')

    def test_missing_tag_says_so(self):
        with self.assertRaises(updates.UpdateError) as e:
            updates.git_target(updates.git_copy(self.clone), {'version': '0.6.0'}, self.clone)
        self.assertIn("v0.6.0", str(e.exception))

    def test_unreachable_repo_says_so(self):
        copy = updates.git_copy(self.clone)
        def _writable(fn, path, _exc):          # git objects are read-only on Windows
            os.chmod(path, 0o700); fn(path)
        __import__('shutil').rmtree(self.bare, onexc=_writable)
        with self.assertRaises(updates.UpdateError) as e:
            updates.git_target(copy, {'version': '0.5.7'}, self.clone)
        self.assertIn("Couldn't get", str(e.exception))


class GitFloors(GitFixture):
    def test_unmet_pyqt_floor_stops_and_leaves_the_tree(self):
        sha = self.publish('0.5.8', qt='6.99')
        before = self.head()
        updates.git_target(updates.git_copy(self.clone), {'version': '0.5.8'}, self.clone)
        with mock.patch.object(updates, '_installed_pyqt', return_value='6.11.0'):
            why = updates.floors_unmet(self.clone, sha)
        self.assertIn("PyQt6 6.99 or newer", why)
        self.assertIn("6.11.0", why)
        self.assertEqual((self.head(), self.version()), (before, '0.5.6'))
        with mock.patch.object(updates, '_installed_pyqt', return_value=None):
            self.assertIn("PyQt6", updates.floors_unmet(self.clone, sha))

    def test_unmet_python_floor(self):
        sha = self.publish('0.5.8', py='9.0')
        updates.git_target(updates.git_copy(self.clone), {'version': '0.5.8'}, self.clone)
        with mock.patch.object(updates, '_installed_pyqt', return_value='6.11.0'):
            self.assertIn("Python 9.0 or newer", updates.floors_unmet(self.clone, sha))

    def test_pyqt6_companions_are_not_pyqt6(self):
        sha = self.publish('0.5.8', deps='"PyQt6-Qt6>=99", "PyQt6-sip >= 99", "PyQt6 >=6.0"')
        updates.git_target(updates.git_copy(self.clone), {'version': '0.5.8'}, self.clone)
        with mock.patch.object(updates, '_installed_pyqt', return_value='6.11.0'):
            self.assertEqual(updates.floors_unmet(self.clone, sha), '')

    def test_floors_met(self):
        sha = self.publish('0.5.8', qt='6.11')
        updates.git_target(updates.git_copy(self.clone), {'version': '0.5.8'}, self.clone)
        with mock.patch.object(updates, '_installed_pyqt', return_value='6.11.0'):
            self.assertEqual(updates.floors_unmet(self.clone, sha), '')


class GitSwitch(GitFixture):
    def test_switch_to_tag(self):
        sha = self.publish('0.5.8')
        updates.git_target(updates.git_copy(self.clone), {'version': '0.5.8'}, self.clone)
        updates.switch_to(self.clone, sha)
        self.assertEqual((self.head(), self.version()), (sha, '0.5.8'))
        c = updates.git_copy(self.clone)
        self.assertEqual((c['ok'], c['mode'], c['ref']), (True, 'tag', 'v0.5.8'))
        updates.switch_to(self.clone, self.run_(self.clone, 'rev-parse', 'v0.5.6'))   # back
        self.assertEqual(self.version(), '0.5.6')

    def test_ff_then_back_on_main(self):
        self.run_(self.clone, 'checkout', '-q', 'main')
        old = self.head()
        sha = self.publish('0.5.8')
        updates.git_target(updates.git_copy(self.clone), {'version': '0.5.8'}, self.clone)
        updates.switch_to(self.clone, sha)
        self.assertEqual((self.head(), self.version()), (sha, '0.5.8'))
        self.assertEqual(self.run_(self.clone, 'symbolic-ref', '--short', 'HEAD'), 'main')
        updates.switch_to(self.clone, old)                 # going back: still on main
        self.assertEqual((self.head(), self.version()), (old, '0.5.7'))
        self.assertEqual(self.run_(self.clone, 'symbolic-ref', '--short', 'HEAD'), 'main')

    def test_switch_to_unknown_commit_says_so(self):
        with self.assertRaises(updates.UpdateError):
            updates.switch_to(self.clone, 'f' * 40)
        self.assertEqual(self.version(), '0.5.6')

    def test_probe_reads_the_version(self):
        self.assertEqual(updates.probe(self.clone, sys.executable, '0.5.6'), (True, '0.5.6'))
        ok, why = updates.probe(self.clone, sys.executable, '0.5.7')
        self.assertFalse(ok)
        self.assertIn("0.5.6", why)

    def test_probe_fails_on_a_broken_checkout(self):
        sha = self.publish('0.5.8', window='raise ImportError("no such module: qt_thing")\n')
        updates.git_target(updates.git_copy(self.clone), {'version': '0.5.8'}, self.clone)
        updates.switch_to(self.clone, sha)
        ok, why = updates.probe(self.clone, sys.executable, '0.5.8')
        self.assertFalse(ok)
        self.assertIn("qt_thing", why)

    def test_state_roundtrip_and_take_outcome_once(self):
        prev = {'sha': 'a' * 40, 'ref': 'v0.5.6', 'version': '0.5.6'}
        cur = {'sha': 'b' * 40, 'ref': 'v0.5.7', 'version': '0.5.7'}
        self.assertIsNone(updates.take_outcome())
        self.assertIsNone(updates.go_back_offer('0.5.7'))
        updates.save_state(prev, cur, 'switching')
        self.assertIsNone(updates.go_back_offer('0.5.7'))     # not finished
        updates.save_state(prev, cur, 'updated')
        self.assertEqual(updates.read_state()['current'], cur)
        self.assertEqual(updates.go_back_offer('0.5.7'), prev)
        self.assertIsNone(updates.go_back_offer('0.5.6'))     # not the copy that runs
        got = updates.take_outcome()
        self.assertEqual((got['outcome'], got['previous'], got['current']),
                         ('updated', prev, cur))
        self.assertIsNone(updates.take_outcome())             # once
        self.assertEqual(updates.go_back_offer('0.5.7'), prev)   # the button stays
        updates.save_state(prev, cur, 'rolled-back', "it didn't start", back=None)
        self.assertEqual(updates.take_outcome()['message'], "it didn't start")
        self.assertIsNone(updates.go_back_offer('0.5.7'))
        updates.save_state(prev, cur, 'updated')
        updates.record_outcome('failed', "Nexus didn't close")    # an abort keeps Go back
        self.assertEqual(updates.go_back_offer('0.5.7'), prev)
        self.assertEqual(updates.take_outcome()['message'], "Nexus didn't close")
        updates.STATE.write_text('not json')
        self.assertIsNone(updates.take_outcome())


class CliGit(GitFixture):
    """nexus-cli --update-prepare (a job: nothing changes) and --update-apply
    (the switch, in a process of its own once the window is gone)."""

    def setUp(self):
        super().setUp()
        for name, val in (('ROOT', self.clone),):
            p = mock.patch.object(updates, name, val)
            p.start()
            self.addCleanup(p.stop)
        p = mock.patch.object(updates, '_installed_pyqt', return_value='6.11.0')
        p.start()
        self.addCleanup(p.stop)

    def cli(self, fn, *args):
        import contextlib
        import io
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit) as ex:
            fn(*args)
        return ex.exception.code, out.getvalue()

    def prepare(self, rel, state='available'):
        """--update-prepare with the release check answering `rel` (forced:
        it never depends on the daily cache or [updates] check)."""
        from nexus.cli import selfupdate
        with mock.patch.object(updates, 'check',
                               return_value={'state': state, **(rel or {})}) as check, \
                mock.patch.object(updates, 'available', return_value=None):
            out = self.cli(selfupdate.cmd_update_prepare)
        self.check_calls = check.call_args_list
        return out

    def test_prepare_emits_update_ready(self):
        sha = self.publish('0.5.8')
        code, out = self.prepare({'version': '0.5.8', 'url': PAGE})
        self.assertEqual(code, 0, out)
        ready = json.loads(out.split('@nexus update-ready ', 1)[1].splitlines()[0])
        self.assertEqual(ready, {'version': '0.5.8', 'sha': sha, 'mode': 'tag'})
        self.assertEqual(self.check_calls, [mock.call(force=True)])
        self.assertEqual(self.version(), '0.5.6')           # prepare never touches the tree

    def test_prepare_refuses_with_reason(self):
        self.publish('0.5.8', qt='6.99')
        code, out = self.prepare({'version': '0.5.8', 'url': PAGE})
        self.assertEqual(code, 1)
        self.assertIn("[!] Nexus 0.5.8 needs PyQt6 6.99 or newer", out)
        self.assertNotIn('update-ready', out)
        (self.clone / 'nexus/__init__.py').write_text('__version__ = "9.9.9"\n')
        code, out = self.prepare({'version': '0.5.8', 'url': PAGE})
        self.assertEqual(code, 1)
        self.assertIn("[!] This copy has local changes.", out)

    def test_prepare_says_why_the_check_found_nothing(self):
        for state, want in (('current', "up to date"), ('failed', "Couldn't check")):
            code, out = self.prepare({'version': '0.5.6'}, state)
            self.assertEqual(code, 1)
            self.assertIn(want, out)

    def test_flags_are_linux_only(self):
        from nexus.cli import entry
        self.assertEqual(entry._FEATURE_OF['update_prepare'], 'git_update')
        self.assertEqual(entry._FEATURE_OF['update_apply'], 'git_update')
        args = entry.build_parser().parse_args(['--update-apply', 'abc'])
        self.assertEqual(args.update_apply, 'abc')

    # ---- --update-apply ----

    def apply(self, sha, window=None, units=('enabled', 'active'), starts=True, restart_rc=0):
        """Run --update-apply with the window socket, systemctl and the new
        window's process faked. `window`: what window_running() says, given
        the processes started so far (default: none before, up once one
        starts if `starts`)."""
        from nexus.cli import selfupdate
        self.spawned, self.systemctl, self.seen = [], [], []

        def running():
            if window is not None:
                return window(self.spawned)
            return bool(self.spawned) and starts

        def systemctl(*args):
            self.systemctl.append(args)
            out = {'is-enabled': units[0], 'is-active': units[1]}.get(args[0], '')
            return mock.Mock(returncode=restart_rc if args[0] == 'restart' else 0,
                             stdout=out + '\n')

        def spawn(argv, **kw):
            self.spawned.append(argv)
            self.seen.append(updates.read_state().get('outcome'))   # what that window reads
            return mock.Mock(**{'poll.return_value': None if starts else 1})
        with mock.patch.object(selfupdate.instance, 'window_running', side_effect=running), \
                mock.patch.object(selfupdate.agent, '_systemctl', side_effect=systemctl), \
                mock.patch.object(selfupdate.platform, 'spawn_detached', side_effect=spawn), \
                mock.patch.object(selfupdate.time, 'sleep'), \
                mock.patch.object(features, 'FEATURES', features.ALL):
            return self.cli(selfupdate.cmd_update_apply, sha)

    def fetched(self, version='0.5.8', **kw):
        sha = self.publish(version, **kw)
        updates.git_target(updates.git_copy(self.clone), {'version': version}, self.clone)
        return sha

    def test_apply_waits_switches_restarts_agent_and_starts_window(self):
        old = self.head()
        sha = self.fetched()
        code, out = self.apply(sha)
        self.assertEqual(code, 0, out)
        self.assertEqual((self.head(), self.version()), (sha, '0.5.8'))
        self.assertIn(('restart', updates_agent_unit()), self.systemctl)
        self.assertEqual(len(self.spawned), 1)
        self.assertEqual(self.spawned[0], [sys.executable, str(self.clone / 'bin' / 'nexus')])
        st = updates.read_state()
        self.assertEqual(st['outcome'], 'updated')
        self.assertEqual(st['previous'], {'sha': old, 'ref': 'v0.5.6', 'version': '0.5.6'})
        self.assertEqual(st['current'], {'sha': sha, 'ref': 'v0.5.8', 'version': '0.5.8'})
        self.assertEqual(updates.go_back_offer('0.5.8')['sha'], old)
        self.assertEqual(self.seen, ['updated'])            # the new window sees how it went
        # Go back: the same command with the previous commit.
        code, out = self.apply(old)
        self.assertEqual(code, 0, out)
        self.assertEqual(self.version(), '0.5.6')
        self.assertEqual(updates.read_state()['outcome'], 'went-back')
        self.assertEqual(self.seen, ['went-back'])
        self.assertIsNone(updates.go_back_offer('0.5.6'))

    def test_agent_not_restarted_unless_enabled_and_active(self):
        for units in (('disabled', 'active'), ('enabled', 'inactive')):
            self.run_(self.clone, 'checkout', '-q', '--detach', 'v0.5.6')
            sha = self.fetched('0.5.8') if units[0] == 'disabled' else \
                self.run_(self.clone, 'rev-parse', 'v0.5.8')
            code, out = self.apply(sha, units=units)
            self.assertEqual(code, 0, out)
            self.assertNotIn('restart', [a[0] for a in self.systemctl])

    def test_window_exit_rolls_back_and_records(self):
        old = self.head()
        sha = self.fetched()
        code, out = self.apply(sha, starts=False)
        self.assertEqual(code, 1)
        self.assertEqual((self.head(), self.version()), (old, '0.5.6'))
        self.assertEqual(len(self.spawned), 2)                  # the new one, then the old one
        self.assertEqual(self.seen[-1], 'rolled-back')          # the old window says so
        st = updates.read_state()
        self.assertEqual(st['outcome'], 'rolled-back')
        self.assertIn("exited", st['message'])
        self.assertEqual(updates.take_outcome()['current']['version'], '0.5.8')

    def test_broken_checkout_rolls_back_before_starting_it(self):
        old = self.head()
        sha = self.fetched(window='raise ImportError("no such module: qt_thing")\n')
        code, out = self.apply(sha)
        self.assertEqual(code, 1)
        self.assertEqual(self.head(), old)
        self.assertEqual(len(self.spawned), 1)                  # only the old one
        self.assertIn("qt_thing", updates.read_state()['message'])
        self.assertNotIn('restart', [a[0] for a in self.systemctl])   # never restarted forward

    def test_window_still_up_aborts_untouched(self):
        old = self.head()
        sha = self.fetched()
        code, out = self.apply(sha, window=lambda spawned: True)
        self.assertEqual(code, 1)
        self.assertIn("[!]", out)
        self.assertEqual(self.head(), old)
        self.assertEqual(self.spawned, [])
        self.assertEqual(updates.read_state()['outcome'], 'failed')

    def test_failed_go_back_keeps_go_back(self):
        old = self.head()
        sha = self.fetched()
        self.apply(sha)
        self.run_(self.clone, 'checkout', '-q', '--detach', sha)
        code, out = self.apply(old, window=lambda spawned: True)    # Nexus didn't close
        self.assertEqual(code, 1)
        self.assertEqual(self.version(), '0.5.8')
        self.assertEqual(updates.go_back_offer('0.5.8')['sha'], old)
        self.assertIn("didn't close", updates.take_outcome()['message'])

    def test_stale_switching_reads_as_failed_and_keeps_go_back(self):
        old = self.head()
        sha = self.fetched()
        self.apply(sha)
        st = updates.read_state()
        updates._write_state({**st, 'outcome': 'switching', 'shown': False,
                              'at': st['at'] - 3600})          # a crash mid-apply, long ago
        self.assertEqual(updates.read_state()['outcome'], 'failed')
        self.assertTrue(updates.read_state()['message'])
        self.assertEqual(updates.go_back_offer('0.5.8')['sha'], old)
        updates._write_state({**st, 'outcome': 'switching', 'at': __import__('time').time()})
        self.assertIsNone(updates.go_back_offer('0.5.8'))          # one under way right now

    def test_apply_rechecks_the_floors(self):
        sha = self.fetched(qt='6.99')
        code, out = self.apply(sha)
        self.assertEqual(code, 1)
        self.assertIn("PyQt6 6.99", out)
        self.assertEqual(self.version(), '0.5.6')
        self.assertEqual(self.spawned, [])

    def test_failed_agent_restart_is_reported_false(self):
        from nexus.cli import selfupdate
        self.apply(self.fetched(), restart_rc=1)
        with mock.patch.object(selfupdate.agent, '_systemctl', side_effect=lambda *a: mock.Mock(
                returncode=1 if a[0] == 'restart' else 0,
                stdout={'is-enabled': 'enabled', 'is-active': 'active'}.get(a[0], ''))), \
                mock.patch.object(features, 'FEATURES', features.ALL):
            self.assertFalse(selfupdate._restart_agent())

    def test_apply_refuses_a_dirty_copy(self):
        old = self.head()
        sha = self.fetched()
        (self.clone / 'nexus/__init__.py').write_text('__version__ = "9.9.9"\n')
        code, out = self.apply(sha)
        self.assertEqual(code, 1)
        self.assertIn("local changes", out)
        self.assertEqual(self.head(), old)


def updates_agent_unit():
    from nexus.cli import agent
    return agent.UNIT_NAME


if __name__ == '__main__':
    unittest.main()
