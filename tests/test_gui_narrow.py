"""The game page in a narrow window (w-275): a niri tile next to another
window leaves the details panel at its 420 px minimum, and the Manage tab
must fit it, since the page can't scroll sideways. Offscreen."""

import os
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import tests.sandbox  # noqa: E402,F401  (HOME -> a temp dir; before any nexus import)

try:
    from PyQt6.QtCore import QPoint
    from PyQt6.QtWidgets import QApplication
    APP = QApplication.instance() or QApplication([])
    from nexus import gui as nx
    from nexus.gui import theme
    from tests.patching import linux_features, set_gui
    from tests.test_gui_launchpanel import info_for
except ImportError:                     # no PyQt6
    nx = None

GAME = {'slug': 'x', 'display_name': 'X', 'source': 'nexus', 'launcher': '/x',
        'wine_prefix': '/tmp/pfx', 'exe': '/x.exe'}


@unittest.skipIf(nx is None, "PyQt6 not available")
@linux_features
class ManageTabFits(unittest.TestCase):
    def setUp(self):
        self._cli_json = nx.cli_json
        set_gui('cli_json', lambda *a, **k: None)
        self._sheet = APP.styleSheet()
        APP.setStyleSheet(theme.build_stylesheet())     # the app's fonts and paddings

    def tearDown(self):
        set_gui('cli_json', self._cli_json)
        APP.setStyleSheet(self._sheet)

    def panel(self, width):
        p = nx.DetailsPanel()
        self.addCleanup(p.deleteLater)
        p.setFixedWidth(width)          # the library's dock sets it (win_library)
        p.resize(width, 900)
        p.show()
        p.show_games([dict(GAME)])
        p.show_tab('manage')
        info = info_for(state='own')                    # tiles, fold hints, suggestions
        info.update({'proton': 'GE-Proton10-25', 'protons': ['GE-Proton10-25'],
                     'exe': '/games/Hollow Knight Silksong/Hollow Knight Silksong.exe'})
        p._apply_info(info, None)
        for sec in (p.sec_launch, p.sec_files, p.sec_trouble):
            sec.set_open(True, remember=False)       # Disclosure.OPEN is shared: no leak
        for _ in range(5):
            QApplication.processEvents()
        self.assertTrue(p.perf.proton_row.isVisible())
        return p

    def right_edge(self, p, w):
        return w.mapTo(p.scroll.viewport(), QPoint(w.width(), 0)).x()

    def test_nothing_is_cut_off_at_any_panel_width(self):
        for width in (nx.DetailsPanel.MIN_W, 520, nx.DetailsPanel.MAX_W):
            with self.subTest(width=width):
                p = self.panel(width)
                view = p.scroll.viewport().width()
                self.assertLessEqual(p.scroll.widget().minimumSizeHint().width(), view)
                self.assertLessEqual(p.scroll.widget().width(), view)
                for w in (p.perf.proton_row, p.perf.seg_via, p.perf.cb_proton):
                    self.assertLessEqual(self.right_edge(p, w), view, w)

    def test_start_from_goes_under_proton_only_when_narrow(self):
        self.assertTrue(self.panel(nx.DetailsPanel.MIN_W).perf.proton_row.stacked())
        self.assertFalse(self.panel(nx.DetailsPanel.MAX_W).perf.proton_row.stacked())

    def test_the_proton_list_stays_usable_when_stacked(self):
        p = self.panel(nx.DetailsPanel.MIN_W)
        self.assertGreaterEqual(p.perf.cb_proton.width(), p.scroll.viewport().width() // 2)


if __name__ == '__main__':
    unittest.main()
