"""Collection polish (w-52): each collection's icon, colour, place and top-bar
pin. Prefs round trip and migration from older library.json files, then the
chips, the collection sheet, menus and the top bar, offscreen."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import tests.sandbox  # noqa: E402,F401  (HOME -> a temp dir; before any nexus import)

try:
    from test_gui_layout import nx, stop_leftovers, check_no_leaked_windows
except ImportError:             # run as tests.<module>
    from tests.test_gui_layout import nx, stop_leftovers, check_no_leaked_windows
from tests.patching import set_gui  # noqa: E402

if nx is not None:
    from PyQt6.QtCore import QEvent, Qt
    from PyQt6.QtGui import QKeyEvent
    from PyQt6.QtWidgets import QApplication, QLabel
    from nexus.icons import COLLECTION_ICONS


def fake_games():
    return [{'slug': s, 'display_name': s.title(), 'source': 'nexus', 'launcher': f'/{s}'}
            for s in ('alpha', 'beta', 'gamma')]


@unittest.skipIf(nx is None, "PyQt6 not available")
class Prefs(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.path = Path(d.name) / 'library.json'
        p = mock.patch.object(nx.LibraryPrefs, 'PATH', self.path)
        p.start()
        self.addCleanup(p.stop)

    def test_an_older_library_json_loads_and_saves_unchanged(self):
        old = {'collections': {'Couch': ['a', 'b'], 'Short': []}, 'favorites': ['a'],
               'future_key': {'x': 1}}
        self.path.write_text(json.dumps(old))
        p = nx.LibraryPrefs()
        self.assertEqual(p.collections, {'Couch': ['a', 'b'], 'Short': []})
        self.assertEqual(p.collection_look, {})
        self.assertIsNone(nx.collection_look('Couch'))           # looks as it always did
        p.save()
        data = json.loads(self.path.read_text())
        self.assertEqual(data['collections'], old['collections'])
        self.assertEqual(list(data['collections']), ['Couch', 'Short'])
        self.assertEqual(data['future_key'], {'x': 1})
        self.assertEqual(data['collection_look'], {})

    def test_theatre_library_accepts_friends_key(self):
        """Play together (w-83) in Theatre: a good friends key is kept, a
        broken one reads as Installed."""
        key = 'friends:76561190000000101,76561190000000102:multi'
        self.path.write_text(json.dumps({'theatre_library': {'sort': 'most', 'show': key}}))
        p = nx.LibraryPrefs()
        self.assertEqual(p.theatre_library, {'sort': 'most', 'show': key, 'view': 'browse'})
        p.save()
        self.assertEqual(nx.LibraryPrefs().theatre_library['show'], key)
        for bad in ('friends:', 'friends:abc', 'friends:1:solo', ['friends:1'], 7):
            self.path.write_text(json.dumps({'theatre_library': {'show': bad}}))
            self.assertEqual(nx.LibraryPrefs().theatre_library['show'], 'installed', bad)

    def test_theatre_library_defaults_bad_values_and_round_trip(self):
        self.assertEqual(nx.LibraryPrefs().theatre_library,
                         {'sort': 'name', 'show': 'installed', 'view': 'browse'})
        self.assertFalse(nx.LibraryPrefs().theatre_hide_gamedb)
        self.path.write_text(json.dumps({'theatre_library': {'sort': 'nope', 'show': 'all'},
                                         'library_state': {'sort': 'most'}}))
        p = nx.LibraryPrefs()
        self.assertEqual(p.theatre_library, {'sort': 'name', 'show': 'all', 'view': 'browse'})
        p.theatre_library = {'sort': 'collection', 'show': 'missing', 'view': 'browse'}
        p.save()
        data = json.loads(self.path.read_text())
        self.assertEqual(data['theatre_library'],
                         {'sort': 'collection', 'show': 'missing', 'view': 'browse'})
        self.assertEqual(data['library_state'], {'sort': 'most'})   # the desktop's, untouched
        self.assertEqual(nx.LibraryPrefs().theatre_library,
                         {'sort': 'collection', 'show': 'missing', 'view': 'browse'})

    def test_theatre_library_view_round_trip(self):
        """w-100: Theatre's Library shows rows ('browse') or All games
        ('all'); anything else reads as rows."""
        self.path.write_text(json.dumps({'theatre_library': {'sort': 'most', 'view': 'all'}}))
        p = nx.LibraryPrefs()
        self.assertEqual(p.theatre_library['view'], 'all')
        p.save()
        self.assertEqual(json.loads(self.path.read_text())['theatre_library']['view'], 'all')
        for bad in ('grid', None, 3, ['all']):
            self.path.write_text(json.dumps({'theatre_library': {'view': bad}}))
            self.assertEqual(nx.LibraryPrefs().theatre_library['view'], 'browse', bad)

    def test_theatre_controls_defaults_bad_values_and_unknown_kept(self):
        """w-63, w-108: Theatre's controls keys default, fall back on junk,
        and a newer version's controls keys survive a save."""
        c = nx.LibraryPrefs().controls
        self.assertEqual({k: c[k] for k in ('theatre_start', 'theatre_on_pad', 'sounds',
                                            'volume', 'week_home', 'theatre_layout',
                                            'ribbon_motion', 'ribbon_classic')},
                         {'theatre_start': 'never', 'theatre_on_pad': False, 'sounds': False,
                          'volume': 50, 'week_home': True, 'theatre_layout': 'tabs',
                          'ribbon_motion': 'input', 'ribbon_classic': False})
        for bad in ('loud', None, True, [], float('nan')):
            self.path.write_text(json.dumps({'controls': {'volume': bad}}))
            self.assertEqual(nx.LibraryPrefs().controls['volume'], 50, bad)
        self.path.write_text(json.dumps({'controls': {
            'theatre_start': 'tv-ish', 'theatre_on_pad': 'yes', 'sounds': 1, 'volume': 147,
            'week_home': 0, 'theatre_layout': 'grid-ish', 'ribbon_motion': ['live'],
            'ribbon_classic': 'yes', 'future': {'x': 1}}}))
        p = nx.LibraryPrefs()
        self.assertEqual(p.controls['theatre_layout'], 'tabs')      # junk: the default
        self.assertEqual(p.controls['ribbon_motion'], 'input')
        self.assertIs(p.controls['ribbon_classic'], False)       # 'yes' is not a real true
        self.assertEqual(p.controls['theatre_start'], 'never')
        self.assertFalse(p.controls['theatre_on_pad'])          # only a real true
        self.assertFalse(p.controls['sounds'])
        self.assertEqual(p.controls['volume'], 100)              # clamped
        self.assertTrue(p.controls['week_home'])                 # only a real false hides it
        self.path.write_text(json.dumps({'controls': {'volume': 34, 'theatre_start': 'tv',
                                                      'theatre_layout': 'ribbon',
                                                      'ribbon_motion': 'live',
                                                      'ribbon_classic': True,
                                                      'future': {'x': 1}}}))
        p = nx.LibraryPrefs()
        self.assertEqual(p.controls['volume'], 30)               # steps of 10
        self.assertEqual(p.controls['theatre_start'], 'tv')
        self.assertEqual((p.controls['theatre_layout'], p.controls['ribbon_motion']),
                         ('ribbon', 'live'))
        self.assertIs(p.controls['ribbon_classic'], True)
        p.controls = {**p.controls, 'sounds': True}
        p.save()
        data = json.loads(self.path.read_text())['controls']
        self.assertEqual(data['future'], {'x': 1})
        self.assertTrue(data['sounds'])
        self.assertEqual(data['volume'], 30)
        self.assertEqual((data['theatre_layout'], data['ribbon_motion']), ('ribbon', 'live'))
        self.assertIs(data['ribbon_classic'], True)

    def test_look_order_round_trip(self):
        p = nx.LibraryPrefs()
        for n in ('Couch', 'Short', 'Spooky'):
            p.add_collection(n)
        self.assertTrue(p.set_collection_look('Couch', icon='sofa', color='foam'))
        self.assertTrue(p.set_collection_look('Spooky', icon='ghost'))
        self.assertTrue(p.move_collection('Spooky', -1))
        self.assertFalse(p.move_collection('Couch', -1))           # already first
        self.assertFalse(p.set_collection_look('Nope', icon='sofa'))
        q = nx.LibraryPrefs()
        self.assertEqual(list(q.collections), ['Couch', 'Spooky', 'Short'])
        self.assertEqual(q.look_of('Couch'), {'icon': 'sofa', 'color': 'foam'})
        self.assertEqual(q.look_of('Spooky'), {'icon': 'ghost'})
        # None puts a choice back to the default; nothing chosen, no entry.
        q.set_collection_look('Spooky', icon=None)
        self.assertNotIn('Spooky', nx.LibraryPrefs().collection_look)

    def test_top_bar_pins_become_library_tabs(self):
        """w-118: a collection pinned to the old top bar (w-52) loads as a
        `col:` category pin, after the ones already there, and loses the
        flag (an empty look goes)."""
        self.path.write_text(json.dumps({
            'collections': {'Couch': [], 'Short': [], 'A': []},
            'category_pins': ['fav', 'col:A'],
            'collection_look': {'Couch': {'icon': 'sofa', 'pinned': True},
                                'Short': {'pinned': True}, 'A': {'pinned': True}}}))
        p = nx.LibraryPrefs()
        self.assertEqual(p.category_pins, ['fav', 'col:A', 'col:Couch', 'col:Short'])
        self.assertEqual(p.collection_look, {'Couch': {'icon': 'sofa'}})
        self.assertEqual(p.pinned_collections(), [])
        p.save()
        q = nx.LibraryPrefs()
        self.assertEqual(q.category_pins, ['fav', 'col:A', 'col:Couch', 'col:Short'])

    def test_rename_carries_the_look_and_delete_drops_it(self):
        p = nx.LibraryPrefs()
        p.add_collection('Couch')
        p.set_collection_look('Couch', color='love')
        self.assertEqual(p.rename_collection('Couch', 'Sofa'), 'Sofa')
        q = nx.LibraryPrefs()
        self.assertEqual(q.look_of('Sofa'), {'color': 'love'})
        self.assertNotIn('Couch', json.loads(self.path.read_text())['collection_look'])
        q.delete_collection('Sofa')
        self.assertEqual(json.loads(self.path.read_text())['collection_look'], {})

    def test_bad_hand_edits_are_dropped_and_new_keys_kept(self):
        self.path.write_text(json.dumps({
            'collections': {'Couch': [], 'Short': []},
            'collection_look': {
                'couch': {'icon': 'sofa', 'color': '#123456', 'pinned': 'yes', 'sort': 'name'},
                'Short': {'icon': 'not-an-icon', 'color': 'gold'},
                'Gone': {'icon': 'sofa'}, 'Bad': 'x'}}))
        p = nx.LibraryPrefs()
        # Matched ignoring case; a newer Nexus's 'sort' survives.
        self.assertEqual(p.look_of('Couch'), {'icon': 'sofa', 'sort': 'name'})
        self.assertEqual(p.look_of('Short'), {'color': 'gold'})
        self.assertNotIn('Gone', p.collection_look)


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
        self.win = nx.MainWindow()
        self.win.prefs.collections = {}
        self.win.prefs.collection_look = {}
        self.win._collections_changed()
        self.win.resize(1400, 850)
        self.win.show()
        self.win._on_library({'games': fake_games(), 'disks': []}, '')
        QApplication.processEvents()

    def tearDown(self):
        stop_leftovers(self.win.jobs)
        self.win.close()
        self.win.deleteLater()
        QApplication.processEvents()
        QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)
        nx.COLLECTION_NAMES[:] = []
        nx.COLLECTION_LOOK.clear()

    def chip_order(self):
        """Your collections in the Filter panel, in order."""
        self.win._feed_filter()
        lay = self.win.facet_panel._groups['yours'].flow
        return [lay.itemAt(i).widget().name for i in range(lay.count())
                if isinstance(lay.itemAt(i).widget(), nx.CollectionChip)]

    def chip(self, name):
        self.win._feed_filter()
        return self.win.facet_panel.chip('yours', f'col:{name}')

    def test_chip_wears_its_icon_and_colour(self):
        w = self.win
        w._create_collection('Couch', 'alpha')
        chip = self.chip('Couch')
        self.assertTrue(chip.icon().isNull())                    # nothing chosen: as before
        w._set_collection_look('Couch', 'icon', 'sofa')
        self.assertIs(self.chip('Couch'), chip)                 # kept, not rebuilt
        self.assertFalse(chip.icon().isNull())
        self.assertEqual(chip._glyph_spec[:3], (COLLECTION_ICONS['sofa'], 14, 'subtext'))
        w._set_collection_look('Couch', 'color', 'love')
        self.assertEqual(chip._glyph_spec[2], 'col_love')
        self.assertEqual(nx.COLLECTION_LOOK['Couch'], {'icon': 'sofa', 'color': 'love'})
        w._set_collection_look('Couch', 'icon', None)             # colour alone: bookmark
        self.assertEqual(chip._glyph_spec[0], COLLECTION_ICONS['bookmark'])

    def test_menus_and_home_use_the_look(self):
        w = self.win
        w.prefs.dashboard = nx.dash_kind_defaults()          # the Collections shelf shown
        w.dashboard.refresh()
        w._create_collection('Couch', 'alpha')
        w._create_collection('Short')
        w._set_collection_look('Short', 'color', 'gold')
        g = w.game('alpha')
        m = nx.build_game_menu(w, g, lambda *a: None)
        sub = next(a.menu() for a in m.actions() if a.menu() and a.text() == "Collections")
        acts = {a.text(): a for a in sub.actions()}
        self.assertTrue(acts['Couch'].icon().isNull())
        self.assertFalse(acts['Short'].icon().isNull())
        m.deleteLater()
        w.go(w.HOME)
        w._set_collection_look('Couch', 'icon', 'sofa')
        QApplication.processEvents()
        QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)   # old rows
        rows = [r for r in w.dashboard.findChildren(nx.ShelfRow) if r.title == 'Couch']
        self.assertEqual(len(rows), 1)
        row = rows[0]
        glyphs = [lab.text() for lab in row.findChildren(QLabel)
                  if getattr(lab, '_icon_spec', None)]
        self.assertIn(COLLECTION_ICONS['sofa'], glyphs)

    def test_move_up_and_down(self):
        w = self.win
        for n in ('A', 'B', 'C'):
            w._create_collection(n)
        chip_b = self.chip('B')
        w._move_collection('C', -1)
        self.assertEqual(self.chip_order(), ['A', 'C', 'B'])
        self.assertEqual(nx.COLLECTION_NAMES, ['A', 'C', 'B'])
        self.assertIs(self.chip('B'), chip_b)
        # Ctrl+→ on a focused chip moves it; from the sheet it opens again on
        # the same row, so A keeps moving it.
        QApplication.sendEvent(self.chip('A'), QKeyEvent(
            QEvent.Type.KeyPress, Qt.Key.Key_Right, Qt.KeyboardModifier.ControlModifier))
        self.assertEqual(self.chip_order(), ['C', 'A', 'B'])
        w._move_collection('A', 1, sheet=True)
        self.assertEqual(self.chip_order(), ['C', 'B', 'A'])
        self.assertTrue(w.sheet.isVisible())
        self.assertEqual(QApplication.focusWidget().text(), "Move up")   # at the end now
        w.sheet.close_sheet()

    def test_sheet_picks_colour_and_icon_inline(self):
        w = self.win
        w._create_collection('Couch')
        w._manage_collection('Couch')
        self.assertTrue(w.sheet.isVisible())
        picker = w.sheet.findChild(nx.CollectionLookPicker)
        self.assertIsNotNone(picker)
        picker.swatches['foam'].click()
        picker.icons['sofa'].click()
        self.assertTrue(w.sheet.isVisible())                     # stays open
        self.assertEqual(w.prefs.look_of('Couch'), {'color': 'foam', 'icon': 'sofa'})
        self.assertTrue(picker.icons['sofa'].isChecked())
        self.assertFalse(picker.icons['bookmark'].isChecked())
        self.assertEqual(self.chip('Couch')._glyph_spec[2], 'col_foam')
        picker.swatches[None].click()
        self.assertEqual(w.prefs.look_of('Couch'), {'icon': 'sofa'})
        w.sheet.close_sheet()

    def test_pin_as_a_library_tab(self):
        """w-118: the sheet's Pin makes the collection a Library tab (no
        top-bar pins any more); rename moves the tab, delete drops it."""
        w = self.win
        self.assertFalse(hasattr(w.topbar, 'pins'))
        w._create_collection('Couch co-op night', 'alpha')
        w._pin_collection('Couch co-op night', True)
        self.assertEqual(w.prefs.category_pins, ['col:Couch co-op night'])
        w.go(w.LIBRARY)
        w.apply_filter()
        self.assertIn('col:Couch co-op night', w.cat_tabs.keys())
        w._rename_collection('Couch co-op night', 'Couch')
        self.assertEqual(w.prefs.category_pins, ['col:Couch'])
        w._pin_collection('Couch', False)
        self.assertEqual(w.prefs.category_pins, [])
        w._pin_collection('Couch', True)
        w._delete_collection('Couch')
        self.assertEqual(w.prefs.category_pins, [])

if __name__ == '__main__':
    unittest.main()


def tearDownModule():
    if nx is not None:
        check_no_leaked_windows()
