"""Drop and paste on the Install page (w-170): drops.classify sorts what a
drop or the clipboard holds; the window hands links to the torrent client
and picks folders, .exe files and installers. Offscreen, CLI stubbed."""

import tempfile
import unittest
from pathlib import Path

import tests.sandbox  # noqa: E402,F401  (HOME -> a temp dir; before any nexus import)

try:
    from test_gui_layout import nx, flush_deletes
except ImportError:             # run as tests.<module>
    from tests.test_gui_layout import nx, flush_deletes
from tests.patching import set_gui  # noqa: E402

from nexus.gui import drops  # noqa: E402

if nx is not None:
    from PyQt6.QtCore import QMimeData, QPoint, QPointF, Qt, QUrl
    from PyQt6.QtGui import QDragEnterEvent, QDragLeaveEvent, QDropEvent
    from PyQt6.QtWidgets import QApplication

MAGNET = 'magnet:?xt=urn:btih:' + 'a' * 40 + '&dn=Hollow+Pines'


class Classify(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = Path(self.tmp.name)
        self.folder = d / 'Hollow Pines [FitGirl Repack]'
        self.folder.mkdir()
        self.torrent = d / 'hollow.torrent'
        self.game = d / 'Game.exe'
        self.setup = d / 'setup_hollow_pines_1.0.exe'
        self.msi = d / 'thing.MSI'
        self.junk = d / 'notes.txt'
        for f in (self.torrent, self.game, self.setup, self.msi, self.junk):
            f.write_bytes(b'x')

    def tearDown(self):
        self.tmp.cleanup()

    def test_every_kind_from_local_paths(self):
        got = drops.classify([str(self.folder), str(self.torrent), str(self.game),
                              str(self.setup), str(self.msi)])
        self.assertEqual(got, [('folder', str(self.folder)), ('torrent', str(self.torrent)),
                               ('exe', str(self.game)), ('installer', str(self.setup)),
                               ('installer', str(self.msi))])

    def test_file_urls_are_read_as_paths(self):
        url = QUrl.fromLocalFile(str(self.folder)).toString() if nx is not None else \
            'file://' + str(self.folder).replace(' ', '%20')
        self.assertEqual(drops.classify([url]), [('folder', str(self.folder))])

    def test_magnet_as_url_and_as_text_counts_once(self):
        self.assertEqual(drops.classify([MAGNET], MAGNET + '\n'), [('magnet', MAGNET)])

    def test_text_lines_several_magnets_and_a_path(self):
        other = MAGNET.replace('a' * 40, 'b' * 40)
        got = drops.classify([], f"  {MAGNET}\n\n{other}\n'{self.torrent}'\n")
        self.assertEqual(got, [('magnet', MAGNET), ('magnet', other),
                               ('torrent', str(self.torrent))])

    def test_junk_is_left_out(self):
        self.assertEqual(drops.classify(
            [str(self.junk), 'https://example.com/x.torrent', str(self.folder / 'missing'),
             'file://otherhost/share/x.torrent'],
            "hello\nmagnet:no\n"), [])
        self.assertEqual(drops.classify([], ''), [])


@unittest.skipIf(nx is None, "PyQt6 not available")
class Window(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._saved = (nx.cli_json, nx.LibraryPrefs.save, nx.CliQuery)
        cls.calls = []
        set_gui('cli_json', lambda args, cb=None, *a, **k: cls.calls.append(args))
        nx.LibraryPrefs.save = lambda self: None
        set_gui('CliQuery', lambda *a, **k: None)
        cls.win = nx.MainWindow()
        cls.win.resize(1300, 850)
        cls.win.show()
        QApplication.processEvents()

    @classmethod
    def tearDownClass(cls):
        cls.win.jobs.jobs.clear()
        cls.win.close()
        cls.win.deleteLater()
        flush_deletes()
        del cls.win
        set_gui('cli_json', cls._saved[0])
        nx.LibraryPrefs.save = cls._saved[1]
        set_gui('CliQuery', cls._saved[2])

    def setUp(self):
        self.calls.clear()
        self.toasts = []
        self.win.toast = lambda text, kind='info', action=None, timeout=0: \
            self.toasts.append((text, kind, action))
        self.win.config['repacks'] = True
        self.win.downloads.data = {'configured': True, 'torrents': []}
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        del self.win.toast
        self.win._theatre = False
        self.tmp.cleanup()

    def drop(self, md):
        ev = QDropEvent(QPointF(10, 10), Qt.DropAction.CopyAction, md,
                        Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        self.win.dropEvent(ev)
        return ev

    def adds(self):
        return [a for a in self.calls if '--torrent-add' in a]

    def test_dropped_magnet_url_reaches_torrent_add_installing_when_done(self):
        md = QMimeData()
        md.setUrls([QUrl(MAGNET)])
        md.setText(MAGNET)
        self.assertTrue(self.drop(md).isAccepted())
        self.assertEqual(self.adds(), [['--torrent-add', MAGNET, '--json', '--auto-install']])
        self.assertTrue(self.win._showing(self.win.INSTALL))

    def test_success_toast_has_undo_that_removes_the_torrent(self):
        got = []
        set_gui('cli_json', lambda args, cb=None, *a, **k: (
            self.calls.append(args),
            cb({'hash': 'f' * 40, 'name': 'Hollow Pines'}, '') if '--torrent-add' in args
            else None))
        try:
            self.win.take_items([('magnet', MAGNET)], pasted=True)
            text, kind, action = self.toasts[-1]
            self.assertIn('Hollow Pines', text)
            self.assertEqual(action[0], "Undo")
            action[1]()
            got = [a for a in self.calls if '--torrent-remove' in a]
        finally:
            set_gui('cli_json', lambda args, cb=None, *a, **k: self.calls.append(args))
        self.assertEqual(got, [['--torrent-remove', 'f' * 40, '--json']])
        self.assertNotIn('--delete-data', got[0])

    def test_dropped_folder_and_exe_are_picked(self):
        folder = Path(self.tmp.name) / 'Some Game'
        folder.mkdir()
        md = QMimeData()
        md.setUrls([QUrl.fromLocalFile(str(folder))])
        self.drop(md)
        self.assertEqual(self.win.install.folder.text(), str(folder))
        exe = Path(self.tmp.name) / 'Game.exe'
        exe.write_bytes(b'x')
        md = QMimeData()
        md.setUrls([QUrl.fromLocalFile(str(exe))])
        self.drop(md)
        self.assertEqual(self.win.install._kind, 'exe')
        self.assertEqual(self.adds(), [])

    def test_theatre_ignores_drops(self):
        self.win._theatre = True
        md = QMimeData()
        md.setText(MAGNET)
        self.drop(md)
        self.assertEqual(self.adds(), [])

    def test_no_client_says_set_up_first(self):
        self.win.downloads.data = {'configured': False, 'torrents': []}
        self.win.take_items([('magnet', MAGNET)])
        self.assertEqual(self.adds(), [])
        self.assertIn("torrent client", self.toasts[-1][0])
        self.assertEqual(self.toasts[-1][2][0], "Set up")

    def test_repacks_off_offers_turn_on(self):
        self.win.config['repacks'] = False
        self.win.take_items([('magnet', MAGNET)])
        self.assertEqual(self.adds(), [])
        self.assertIn("Repack features are off", self.toasts[-1][0])
        self.assertEqual(self.toasts[-1][2][0], "Turn on")

    def test_paste_on_the_page_adds_a_magnet(self):
        self.win.open_install()
        QApplication.clipboard().setText(MAGNET)
        self.win.install.setFocus()
        self.win.install.paste()
        self.assertEqual(self.adds(), [['--torrent-add', MAGNET, '--json', '--auto-install']])

    def test_paste_in_a_text_field_is_untouched(self):
        self.win.open_install()
        QApplication.clipboard().setText(MAGNET)
        self.win.install.folder.setText('/d/x')              # a pick: the title can be edited
        self.win.install._edit_name()
        self.win.install.name.setFocus()
        QApplication.processEvents()
        if QApplication.focusWidget() is not self.win.install.name:
            self.skipTest("no focus offscreen")
        self.win.install.paste()
        self.assertEqual(self.adds(), [])

    def test_paste_of_nothing_useful_says_so(self):
        self.win.open_install()
        QApplication.clipboard().setText("just words")
        self.win.install.setFocus()
        self.win.install.paste()
        self.assertEqual(self.adds(), [])
        self.assertIn("Nothing to add", self.toasts[-1][0])

    def enter(self, md):
        ev = QDragEnterEvent(QPoint(10, 10), Qt.DropAction.CopyAction, md,
                             Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        self.win.dragEnterEvent(ev)
        return ev

    def test_drag_over_install_lights_the_zone(self):
        zone = self.win.install.drop_zone
        self.win.open_install()
        md = QMimeData()
        md.setUrls([QUrl(MAGNET)])
        self.assertTrue(self.enter(md).isAccepted())
        self.assertTrue(zone.property('hover'))
        self.win.dragLeaveEvent(QDragLeaveEvent())
        self.assertFalse(zone.property('hover'))
        self.enter(md)
        self.drop(md)
        self.assertFalse(zone.property('hover'))

    def test_drag_lights_nothing_elsewhere_or_for_junk(self):
        zone = self.win.install.drop_zone
        md = QMimeData()
        md.setUrls([QUrl(MAGNET)])
        self.win.go(self.win.HOME)
        self.enter(md)
        self.assertFalse(zone.property('hover'))
        self.win.open_install()
        junk = QMimeData()
        junk.setText("just words")
        self.enter(junk)
        self.assertFalse(zone.property('hover'))
        self.win._theatre = True
        self.enter(md)
        self.assertFalse(zone.property('hover'))


if __name__ == '__main__':
    unittest.main()
