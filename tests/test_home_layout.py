"""Home's model modules (w-276): the layout and what the widgets say work
without Qt, so they can be tested and reused without a window."""

import subprocess
import sys
import unittest
from pathlib import Path

import tests.sandbox  # noqa: F401  (before anything from nexus)
from nexus.gui import home_facts as F, home_layout as L

REPO = Path(__file__).resolve().parent.parent

# A fresh Python where PyQt6 can't be imported and nexus.gui is only a folder
# (its __init__ is the window), loading one module.
NO_QT = """
import importlib, sys, types
class NoQt:
    def find_spec(self, name, *a):
        if name.split('.')[0] == 'PyQt6':
            raise ImportError('Qt asked for: ' + name)
sys.meta_path.insert(0, NoQt())
import nexus
gui = types.ModuleType('nexus.gui')
gui.__path__ = [nexus.__path__[0] + '/gui']
sys.modules['nexus.gui'] = gui
importlib.import_module('nexus.gui.' + sys.argv[1])
"""


class WithoutQt(unittest.TestCase):
    def test_the_model_modules_load_without_qt(self):
        for name in ('home_layout', 'home_facts'):
            with self.subTest(name):
                r = subprocess.run([sys.executable, '-c', NO_QT, name], cwd=REPO,
                                   capture_output=True, text=True, timeout=60)
                self.assertEqual(r.returncode, 0, r.stderr[-800:])


class Layout(unittest.TestCase):
    def test_normalize_is_stable_and_keeps_every_kind_once(self):
        once = L.dash_normalize([{'id': 'week', 'size': 'nonsense'}, {'id': 'gone'},
                                 {'id': 'week', 'size': 'small'}])
        ids = [i['id'] for i in once]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertNotIn('gone', ids)
        self.assertEqual({k[0] for k in L.DASH_KINDS} - set(ids), set())
        for i in once:
            self.assertIn(i['size'], L.DASH_SIZES[i['id'].split(':')[0]])
        self.assertEqual(L.dash_normalize(once), once)

    def test_grid_places_everything_inside_its_columns(self):
        items = [i for i in L.dash_default() if not i.get('hidden')]
        for cols in (1, 2, 3):
            with self.subTest(cols=cols):
                cells = [(r, c) for _id, row, col, span, rows in L.dash_grid(items, cols)
                         for r in range(row, row + rows) for c in range(col, col + span)]
                self.assertEqual(len(cells), len(set(cells)))              # nothing overlaps
                self.assertTrue(all(0 <= c < cols for _r, c in cells))


class Facts(unittest.TestCase):
    def test_no_save_facts_says_so(self):
        rows = F.save_rows({'slug': 'a', 'display_name': 'Tin Harbour'}, None)
        self.assertEqual([r[0] for r in rows], ['sub', 'empty'])

    def test_week_compare(self):
        self.assertEqual(F.week_compare(100, 70), "+30 min on last week")


if __name__ == '__main__':
    unittest.main()
