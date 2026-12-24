"""The Install page's Downloading rows and covers (w-173): the row says what
the Downloads page says, the "Installs when done" toggle flips auto_install
and survives the poll, and a cover comes from the Steam appid, then
SteamGridDB by name (only with a key), else the placeholder. Offscreen; no
network (ArtCache.fetch and the CLI job are patched)."""

import tempfile
import unittest
from pathlib import Path
from unittest import mock

import tests.sandbox  # noqa: E402,F401  (HOME -> a temp dir; before any nexus import)

try:
    from test_gui_layout import nx, flush_deletes
except ImportError:             # run as tests.<module>
    from tests.test_gui_layout import nx, flush_deletes
from tests.patching import patch_cli, patch_gui  # noqa: E402

from nexus import pipeline, torrent  # noqa: E402
from nexus.gui.covers import search_name, steam_cover_url  # noqa: E402

if nx is not None:
    from PyQt6.QtGui import QColor, QImage
    from PyQt6.QtWidgets import QApplication
    from nexus.gui.art import ART
    from nexus.gui.pipeline_view import state_text

H = 'a' * 40
SGDB_URL = 'https://cdn2.steamgriddb.com/grid/thumb/hollow.jpg'


def row(**kw):
    return {'hash': H, 'name': 'Hollow Pines [FitGirl Repack]', 'tracked': True,
            'percent': 42.0, 'rate': 14e6, 'size': 22e9, 'state': 'downloading',
            'auto_install': True, 'appid': '4711', **kw}


def card_of(r):
    return pipeline._card(r, None, 1e9, lambda p: False)


def put_image(url, colour='#c03020'):
    ART.dir.mkdir(parents=True, exist_ok=True)
    img = QImage(60, 90, QImage.Format.Format_ARGB32)
    img.fill(QColor(colour))
    assert img.save(str(ART._path(url)), 'PNG')


class Names(unittest.TestCase):
    def test_search_name(self):
        for folder, want in (("Hollow Pines [FitGirl Repack]", "Hollow Pines"),
                             ("Half-Life 2 (v1.2) + 2 DLCs", "Half-Life 2"),
                             ("Game_Name_v1.2", "Game Name"),
                             ("Iron Lantern - Deluxe", "Iron Lantern")):
            self.assertEqual(search_name(folder), want)
        self.assertEqual(steam_cover_url('4711')[-19:], 'library_600x900.jpg')
        self.assertIsNone(steam_cover_url(None))
        self.assertIsNone(steam_cover_url('abc'))


class Cli(unittest.TestCase):
    def test_set_auto_install_flips_one_tracked_torrent(self):
        self.addCleanup(torrent.TRACKED.unlink, missing_ok=True)
        with torrent.edit_tracked() as t:
            t[H] = {'name': 'x', 'auto_install': True, 'installed': False}
        self.assertTrue(torrent.set_auto_install(H, False))
        self.assertFalse(torrent.load_tracked()[H]['auto_install'])
        self.assertTrue(torrent.set_auto_install(H, True))
        self.assertTrue(torrent.load_tracked()[H]['auto_install'])
        self.assertFalse(torrent.set_auto_install('b' * 40, True))     # not ours

    def test_folder_cover_asks_once_per_name(self):
        import nexus.cli as cli
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        calls = []

        def fake_json(path, key):
            calls.append(path)
            if path.startswith('/search/autocomplete/'):
                return [{'id': 7}], None
            return [{'id': 1, 'url': SGDB_URL.replace('/thumb', ''), 'thumb': SGDB_URL,
                     'width': 600, 'height': 900}], None
        with patch_cli('SGDB_CACHE', Path(tmp.name)), patch_cli('_sgdb_json', fake_json):
            got = cli.folder_cover('Hollow Pines', 'k')
            self.assertEqual(got, {'url': SGDB_URL, 'error': None})
            n = len(calls)
            self.assertEqual(cli.folder_cover('hollow pines', 'k')['url'], SGDB_URL)
            self.assertEqual(len(calls), n)                            # cached: no request


@unittest.skipIf(nx is None, "PyQt6 not available")
class Rows(unittest.TestCase):
    def setUp(self):
        from nexus.gui.install import InstallPage
        self.jobs = []
        p = patch_gui('cli_json', lambda args, cb, *a, **k: self.jobs.append(args))
        p.start()
        self.addCleanup(p.stop)
        self.page = InstallPage()
        self.page.resize(1440, 900)
        self.page.show()
        self.addCleanup(self.page.deleteLater)
        self.addCleanup(flush_deletes)

    def rows(self):
        return self.page._dl_rows

    def test_row_text_is_the_downloads_pages(self):
        r = row()
        c = card_of(r)
        self.page.set_downloads([r], [c])
        w = self.rows()[H]
        self.assertEqual(w.state.text(), state_text(c))
        self.assertIn("of", w.state.text())
        self.assertEqual(w.name.text(), c['title'])
        self.assertEqual(w.bar.value(), int(1000 * c['overall']))

    def test_rows_are_kept_between_polls(self):
        r = row()
        self.page.set_downloads([r], [card_of(r)])
        w = self.rows()[H]
        self.page.set_downloads([row(percent=50.0)], [card_of(row(percent=50.0))])
        self.assertIs(self.rows()[H], w)
        self.assertEqual(self.page.dl_list.count(), 1)
        self.page.set_downloads([row(installed=True)], [])
        QApplication.processEvents()
        self.assertEqual(self.rows(), {})
        self.assertFalse(self.page.dl_box.isVisibleTo(self.page))

    def test_toggle_flips_auto_install_and_survives_the_poll(self):
        sent = []
        self.page.auto_install.connect(lambda h, on: sent.append((h, on)))
        self.page.set_downloads([row()], [])
        w = self.rows()[H]
        self.assertTrue(w.chip.isChecked())
        self.assertEqual(w.chip.text(), "Installs when done")
        w.chip.click()
        self.assertEqual(sent, [(H, False)])
        self.assertEqual(w.chip.text(), "Won't install")
        self.page.set_downloads([row()], [])           # a poll before the CLI finished
        self.assertFalse(w.chip.isChecked())
        self.page.set_downloads([row(auto_install=False)], [])     # the poll caught up
        self.assertFalse(w.chip.isChecked())
        self.assertEqual(self.page._auto_want, {})
        self.assertEqual(sent, [(H, False)])           # no echo from the poll
        w.chip.click()
        self.assertEqual(sent[-1], (H, True))
        self.page.auto_install_failed(H)               # the CLI said no
        self.assertFalse(w.chip.isChecked())

    def test_window_runs_the_cli_flag(self):
        from nexus.gui.win_downloads import DownloadsMixin
        DownloadsMixin._set_auto_install(mock.Mock(), H, False)
        self.assertEqual(self.jobs[-1], ['--torrent-auto-install', H, 'off', '--json'])
        DownloadsMixin._set_auto_install(mock.Mock(), H, True)
        self.assertEqual(self.jobs[-1], ['--torrent-auto-install', H, 'on', '--json'])


@unittest.skipIf(nx is None, "PyQt6 not available")
class Covers(unittest.TestCase):
    def setUp(self):
        from nexus.gui.install import InstallPage
        self.asked, self.fetched = [], []

        def fake_fetch(url, cb, on_fail=None):
            self.fetched.append(url)
            if ART.cached(url):
                cb(ART.cached(url))
            elif on_fail:
                on_fail()
        for target, fake in ((ART, 'fetch'),):
            p = mock.patch.object(target, fake, fake_fetch)
            p.start()
            self.addCleanup(p.stop)
        p = patch_gui('cli_json', lambda args, cb, *a, **k: self.asked.append((args, cb))
                      if args[0] == '--folder-cover' else None)
        p.start()
        self.addCleanup(p.stop)
        self.page = InstallPage()
        self.page.resize(1440, 900)
        self.page.show()
        self.addCleanup(self.page.deleteLater)
        self.addCleanup(flush_deletes)
        self.url = steam_cover_url('4711')
        ART._path(self.url).unlink(missing_ok=True)
        ART._path(SGDB_URL).unlink(missing_ok=True)
        self.addCleanup(ART._path(self.url).unlink, missing_ok=True)
        self.addCleanup(ART._path(SGDB_URL).unlink, missing_ok=True)

    def settle(self, n=10):
        import time
        t = time.time()
        while time.time() - t < n / 10:
            QApplication.processEvents()
            time.sleep(0.01)

    def cands(self, **kw):
        self.page._scanned({'candidates': [
            {'name': 'Hollow Pines', 'path': '/d/hp', 'size_bytes': 1e9, 'mtime': 1e9,
             'appid': '4711', **kw},
            {'name': 'Saltmarsh Run [FitGirl Repack]', 'path': '/d/sr', 'size_bytes': 1e9,
             'mtime': 5e8}], 'scan_dirs': ['/d']}, '')
        return [self.page.scan_flow.itemAt(i).widget() for i in range(self.page.scan_flow.count())]

    @staticmethod
    def colour(card):
        return QColor(card.art.pixmap().toImage().pixel(card.art.width() // 2, 4)).name()

    def test_tracked_appid_shows_its_steam_cover(self):
        put_image(self.url, '#c03020')
        a, b = self.cands()
        self.settle()
        self.assertEqual(self.colour(a), '#c03020')
        self.assertNotEqual(self.colour(b), '#c03020')       # untracked: the placeholder
        self.assertEqual(self.fetched, [])                   # already cached: no request

    def test_cover_arriving_later_replaces_the_placeholder(self):
        a, _b = self.cands()
        self.assertNotEqual(self.colour(a), '#c03020')
        put_image(self.url, '#c03020')
        self.page.covers._steam.discard('steam:4711')
        self.page.covers._steam_failed.clear()
        self.page.covers.ready.emit()
        self.settle()
        self.assertEqual(self.colour(a), '#c03020')

    def test_no_key_means_no_name_lookup(self):
        self.cands()
        self.cands(appid=None)
        self.settle(3)
        self.assertEqual(self.asked, [])

    def test_name_goes_to_steamgriddb_only_with_a_key(self):
        self.page.open({'api_key': 'k', 'repacks': True})
        a, b = self.cands(appid=None)
        self.settle(3)
        names = sorted(args[1] for args, _cb in self.asked)
        self.assertEqual(names, ['Hollow Pines', 'Saltmarsh Run'])
        self.assertTrue(all(args[0] == '--folder-cover' for args, _cb in self.asked))
        n = len(self.asked)
        self.cands(appid=None)                               # a rescan asks nothing again
        self.settle(3)
        self.assertEqual(len(self.asked), n)
        put_image(SGDB_URL, '#2040c0')
        for args, cb in list(self.asked):
            cb({'url': SGDB_URL, 'error': None}, '')
        self.settle()
        cards = [self.page.scan_flow.itemAt(i).widget() for i in range(2)]
        self.assertEqual(self.colour(cards[0]), '#2040c0')

    def test_missing_steam_cover_falls_back_to_the_name(self):
        self.page.open({'api_key': 'k', 'repacks': True})
        self.cands()                                         # appid 4711, nothing cached
        self.settle(3)
        self.assertIn(self.url, self.fetched)
        self.assertIn('Hollow Pines', [args[1] for args, _cb in self.asked])

    def test_a_card_deleted_before_the_cover_arrives_is_safe(self):
        self.cands()
        put_image(self.url, '#c03020')
        old = self.page.scan_flow.itemAt(0).widget()
        self.page._scanned({'candidates': [], 'scan_dirs': []}, '')
        flush_deletes()
        self.page.covers.ready.emit()
        self.settle(3)
        self.assertTrue(old is not None)

    def test_panel_cover_follows_the_pick(self):
        put_image(self.url, '#c03020')
        a, _b = self.cands()
        with patch_gui('cli_json', lambda *a, **k: None):
            self.page._pick('/d/hp', 'Hollow Pines')
        self.settle()
        img = self.page.cover.pixmap().toImage()
        self.assertEqual(QColor(img.pixel(img.width() // 2, 4)).name(), '#c03020')


if __name__ == '__main__':
    unittest.main()
