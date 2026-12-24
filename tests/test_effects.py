"""w-223 effects engine: the gate, the background texture tiles, their bake
into GradientBackground's cached base, and the window's say-so (desktop Home
and Theatre only). Offscreen."""

import shutil
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

import os

import tests.sandbox  # noqa: E402,F401  (HOME -> a temp dir; before any nexus import)

try:
    from test_gui_layout import nx
except ImportError:             # run as tests.<module>
    from tests.test_gui_layout import nx
try:
    from test_gui_ribbon import _RibbonWindow
except ImportError:
    from tests.test_gui_ribbon import _RibbonWindow

if nx is not None:
    from PyQt6.QtGui import QColor, QImage
    from PyQt6.QtWidgets import QApplication
    from nexus.gui import art, effects, motion as motion_mod, snow
    from nexus.gui.theme import LOOK

COLOURS = ('#f5ead6', '#e8692c', '#e8b23a')


def _alphas(img):
    return [img.pixelColor(x, y).alpha() for y in range(img.height()) for x in range(img.width())]


@unittest.skipIf(nx is None, "PyQt6 not available")
class Mode(unittest.TestCase):
    def test_table_matches_snow(self):
        for on in (True, False):
            for awake in (True, False):
                for motion in (True, False):
                    for glow in (0.0, 1.0):
                        for contrast in (True, False):
                            kw = dict(motion=motion, glow=glow, contrast=contrast)
                            self.assertEqual(effects.effect_mode(on, awake, **kw),
                                             snow.snow_mode(on, awake, **kw))
        m = effects.effect_mode
        self.assertEqual(m(True, True, motion=True, glow=1.0, contrast=False), 'run')
        self.assertEqual(m(True, True, motion=False, glow=1.0, contrast=False), 'still')
        self.assertEqual(m(True, False, motion=True, glow=1.0, contrast=False), 'still')
        self.assertEqual(m(True, True, motion=True, glow=0.0, contrast=False), 'none')
        self.assertEqual(m(True, True, motion=True, glow=1.0, contrast=True), 'none')

    def test_snow_mode_is_the_engine(self):
        with mock.patch.object(effects, 'effect_mode', return_value='still') as em:
            self.assertEqual(snow.snow_mode(True, True, motion=True, glow=1.0, contrast=False),
                             'still')
        em.assert_called_once()


@unittest.skipIf(nx is None, "PyQt6 not available")
class Tile(unittest.TestCase):
    def setUp(self):
        QApplication.instance() or QApplication([])

    def test_off_and_unknown_are_none(self):
        self.assertIsNone(effects.texture_tile('grain', 'off', COLOURS))
        self.assertIsNone(effects.texture_tile('none', 'subtle', COLOURS))
        self.assertIsNone(effects.texture_tile('snow', 'subtle', COLOURS))
        self.assertIsNone(effects.texture_tile('grain', 'loud', COLOURS))

    def test_grain_is_seeded_noise_in_the_ink(self):
        a = effects.texture_tile('grain', 'subtle', COLOURS, 1.0, 7)
        b = effects.texture_tile('grain', 'subtle', COLOURS, 1.0, 7)
        c = effects.texture_tile('grain', 'subtle', COLOURS, 1.0, 8)
        self.assertIsInstance(a, QImage)
        self.assertEqual(a, b)                               # same seed, same grain
        self.assertNotEqual(a, c)
        al = _alphas(a)
        self.assertGreater(len(set(al)), 8)                  # noise, not a flat fill
        self.assertLessEqual(max(al), round(255 * effects.LEVELS['grain'][0]) + 1)
        px = a.pixelColor(*next((x, y) for y in range(a.height()) for x in range(a.width())
                                if a.pixelColor(x, y).alpha() > 6))
        self.assertLess(abs(px.red() - 0xf5), 40)            # the ink's colour
        full = effects.texture_tile('grain', 'full', COLOURS, 1.0, 7)
        self.assertGreater(max(_alphas(full)), max(al))      # strength scales

    def test_grain_follows_dpr(self):
        one = effects.texture_tile('grain', 'subtle', COLOURS, 1.0)
        two = effects.texture_tile('grain', 'subtle', COLOURS, 2.0)
        self.assertEqual(two.width(), 2 * one.width())
        self.assertEqual(two.devicePixelRatio(), 2.0)

    def test_grain_at_a_fractional_dpr(self):
        for dpr in (1.1, 1.25, 1.5):
            t = effects.texture_tile('grain', 'full', COLOURS, dpr, 7)
            self.assertEqual(t.width() % 4, 0, dpr)          # Alpha8 rows stay 4-byte aligned
            self.assertEqual(t.width(), t.height())
            self.assertGreaterEqual(t.width(), round(effects.GRAIN_SIDE * dpr))
            al = _alphas(t)
            self.assertGreater(len(set(al)), 8, dpr)         # still noise, not a sheared mess
            self.assertLessEqual(max(al), round(255 * effects.LEVELS['grain'][1]) + 1)

    def test_dots_are_painted_in_the_accent(self):
        t = effects.texture_tile('dots', 'subtle', COLOURS)
        al = _alphas(t)
        self.assertEqual(min(al), 0)                         # paper between the dots
        self.assertGreater(max(al), 0)
        c = t.pixelColor(0, 0)
        self.assertGreater(c.alpha(), 0)                     # a dot on the corner
        self.assertLess(abs(c.red() - 0xe8), 30)            # pixelColor: un-premultiplied
        self.assertLess(abs(c.green() - 0x69), 30)

    def test_tint_is_a_flat_fill_of_the_partner(self):
        t = effects.texture_tile('tint', 'full', COLOURS)
        self.assertEqual(len(set(_alphas(t))), 1)
        self.assertEqual(t.pixelColor(0, 0).alpha(), round(255 * effects.LEVELS['tint'][1]))

    def test_pure_qimage(self):
        for preset in effects.TEXTURES:
            self.assertIsInstance(effects.texture_tile(preset, 'subtle', COLOURS), QImage)


@unittest.skipIf(nx is None, "PyQt6 not available")
class Nave(unittest.TestCase):
    """w-238: Vespers' nave behind Theatre, one still image, clear in the
    middle where the games sit."""

    def setUp(self):
        QApplication.instance() or QApplication([])

    def test_size_dpr_and_a_clear_middle(self):
        img = effects.nave_image(400, 250, ('#e8e3d6', '#dc4851'), 2.0)
        self.assertEqual((img.width(), img.height()), (800, 500))
        self.assertAlmostEqual(img.devicePixelRatio(), 2.0)
        mid = img.pixelColor(400, 330).alpha()                 # the middle, below the rose
        edge = max(img.pixelColor(x, y).alpha() for x in range(0, 800, 8) for y in range(0, 500, 8))
        self.assertLess(mid, 40)
        self.assertGreater(edge, 60)
        self.assertIsNone(effects.nave_image(0, 10, ('#fff', '#f00')))

    def test_same_seed_same_image(self):
        a = effects.nave_image(160, 100, ('#e8e3d6', '#dc4851'))
        b = effects.nave_image(160, 100, ('#e8e3d6', '#dc4851'))
        self.assertEqual(a, b)


class VespersWindow(_RibbonWindow):
    """Vespers worn (the bundled file): stone behind desktop Home, the nave
    behind Theatre only, never both layers at once."""

    def setUp(self):
        super().setUp()
        from nexus.gui import theme, widgets
        self.theme = theme
        p = mock.patch.object(widgets, 'in_thread', side_effect=lambda fn, cb: cb(fn(), None))
        p.start()
        self.addCleanup(p.stop)
        self.addCleanup(lambda: theme.EVENT.update(key=None, knobs={}))
        self.win.set_appearance({**self.win.prefs.appearance, **theme.PRESETS['vespers'][1]},
                                save=False)
        QApplication.processEvents()

    def test_stone_on_home_nave_in_theatre_only(self):
        w = self.win
        self.assertEqual(self.theme.EVENT['key'], 'vespers')
        w.go(w.HOME)
        QApplication.processEvents()
        self.assertEqual(w.background.layer, ('stone', 'subtle'))
        self.assertIsNone(w.background.record)                 # no nave on the desktop
        w.set_theatre(True)
        QApplication.processEvents()
        t = w._nave._timer                                     # the debounced re-render
        if t.isActive():
            t.stop()
            t.timeout.emit()
        self.assertIsNotNone(w.background.record)
        self.assertEqual(w.background.record[1], w.background.rect())
        with mock.patch.dict(LOOK, {'contrast': True}):
            w._sync_record()
            self.assertIsNone(w.background.record)             # the gate closes it
        w._sync_record()
        w.set_theatre(False)
        QApplication.processEvents()
        self.assertIsNone(w.background.record)


class MaskTile(unittest.TestCase):
    """w-238: one engine draws every bundled mask (cracks, drips, stone) in a
    theme colour, anchored to an edge or a corner, cached per size."""
    RED = '#dc4851'

    def setUp(self):
        QApplication.instance() or QApplication([])
        effects._TILES.clear()

    def test_tinted_and_clear_outside(self):
        t = effects.mask_tile('drop', 30, 60, self.RED, anchor='top')
        self.assertIsInstance(t, QImage)
        self.assertEqual((t.width(), t.height()), (30, 60))
        full = [t.pixelColor(x, y) for y in range(60) for x in range(30)
                if t.pixelColor(x, y).alpha() == 255]
        self.assertTrue(full)                                # the drip itself
        self.assertEqual(full[0].name(), self.RED)           # in the colour
        self.assertEqual(t.pixelColor(0, 59).alpha(), 0)     # beside the drop: clear

    def test_alpha_scales(self):
        t = effects.mask_tile('drop', 30, 60, self.RED, anchor='top', alpha=0.35)
        self.assertLessEqual(max(_alphas(t)), round(255 * 0.35) + 1)

    def test_corner_impact_fades_out(self):
        t = effects.mask_tile('crack-light', 200, 120, '#e8e3d6', anchor='top-right',
                              share=1.2, fade_to=150)
        near = [t.pixelColor(x, y).alpha() for y in range(0, 30) for x in range(170, 200)]
        self.assertGreater(max(near), 100)                   # cracks at the impact corner
        far = [t.pixelColor(x, y).alpha() for y in range(90, 120) for x in range(0, 30)]
        self.assertEqual(max(far), 0)                        # gone by the far corner

    def test_cached_and_loaded_once(self):
        effects._MASKS.clear()
        real = effects._load_mask
        with mock.patch.object(effects, '_load_mask', side_effect=real) as load:
            a = effects.mask_tile('goo', 120, 30, self.RED, anchor='top')
            b = effects.mask_tile('goo', 120, 30, self.RED, anchor='top')
            effects.mask_tile('goo', 160, 30, self.RED, anchor='top')
        self.assertIs(a, b)
        self.assertEqual(load.call_count, 1)

    def test_lru_is_capped(self):
        for i in range(effects.TILE_CAP + 10):
            effects.mask_tile('drop', 10 + i, 20, self.RED, anchor='top')
        self.assertEqual(len(effects._TILES), effects.TILE_CAP)

    def test_bytes_are_capped_too(self):
        with mock.patch.object(effects, 'TILE_BYTES', 3 * 200 * 200 * 4):
            for i in range(6):
                effects.mask_tile('drop', 200, 200, self.RED, alpha=0.1 + i / 10)
            self.assertLessEqual(sum(t.sizeInBytes() for t in effects._TILES.values()),
                                 3 * 200 * 200 * 4)
            self.assertEqual(len(effects._TILES), 3)

    def test_top_anchor_repeats_along_the_edge(self):
        m = effects._mask('goo')
        mw = round(20 * m.width() / m.height())             # the mask at 20 px high
        t = effects.mask_tile('goo', mw * 4, 20, self.RED, anchor='top')
        col = lambda x: [t.pixelColor(x, y).alpha() for y in range(20)]   # noqa: E731
        self.assertEqual(col(mw // 3), col(mw + mw // 3))
        self.assertEqual(col(mw // 3), col(3 * mw + mw // 3))

    def test_ramp_fades_in_along_x(self):
        t = effects.mask_tile('goo', 200, 20, self.RED, anchor='top', ramp=(0.3, 0.6))
        self.assertEqual(max(t.pixelColor(x, 2).alpha() for x in range(0, 55)), 0)
        self.assertGreater(max(t.pixelColor(x, 2).alpha() for x in range(130, 200)), 200)

    def test_drip_edge_falls_back_to_goo_and_smoke_to_none(self):
        with tempfile.TemporaryDirectory() as d:
            shutil.copy(effects.MASK_DIR / 'goo.png', d)
            with mock.patch.object(effects, 'MASK_DIR', Path(d)), \
                    mock.patch.dict(effects._MASKS, clear=True):
                edge = effects.mask_tile('drip-edge', 90, 20, self.RED, anchor='top')
                goo = effects.mask_tile('goo', 90, 20, self.RED, anchor='top')
                self.assertEqual(edge, goo)
                self.assertIsNone(effects.mask_tile('smoke', 90, 20, self.RED))
                self.assertIsNone(effects.mask_tile('no-such', 90, 20, self.RED))

    def test_a_dropped_in_drip_edge_wins(self):
        with tempfile.TemporaryDirectory() as d:
            shutil.copy(effects.MASK_DIR / 'goo.png', d)
            shutil.copy(effects.MASK_DIR / 'drop.png', Path(d) / 'drip-edge.png')
            with mock.patch.object(effects, 'MASK_DIR', Path(d)), \
                    mock.patch.dict(effects._MASKS, clear=True):
                edge = effects.mask_tile('drip-edge', 90, 20, self.RED, anchor='top')
                goo = effects.mask_tile('goo', 90, 20, self.RED, anchor='top')
                self.assertNotEqual(edge, goo)

    def test_dpr(self):
        t = effects.mask_tile('drop', 30, 60, self.RED, anchor='top', dpr=2.0)
        self.assertEqual((t.width(), t.height(), t.devicePixelRatio()), (60, 120, 2.0))

    def test_pure_qimage_on_a_thread(self):
        out = []
        th = threading.Thread(target=lambda: out.append(effects.mask_tile(
            'crack-dense', 64, 64, self.RED, anchor='bottom-right', fade_to=60, dpr=1.5)))
        th.start()
        th.join()
        self.assertIsInstance(out[0], QImage)
        self.assertGreater(max(_alphas(out[0])), 0)

    def test_stone_is_the_grey_photo_at_8_percent(self):
        self.assertIn('stone', effects.TEXTURES)
        self.assertEqual(effects.LEVELS['stone'], (0.08, 0.12))
        t = effects.texture_tile('stone', 'subtle', COLOURS)
        self.assertIsInstance(t, QImage)
        al = _alphas(t)
        self.assertGreater(len(set(al)), 8)                  # a picture, not a fill
        self.assertLessEqual(max(al), round(255 * 0.08) + 1)
        px = t.pixelColor(*next((x, y) for y in range(t.height()) for x in range(t.width())
                                if t.pixelColor(x, y).alpha() > 4))
        self.assertLess(abs(px.red() - 0xf5), 60)            # the ink, grey
        full = effects.texture_tile('stone', 'full', COLOURS)
        self.assertGreater(max(_alphas(full)), max(al))


@unittest.skipIf(nx is None, "PyQt6 not available")
class Background(unittest.TestCase):
    """GradientBackground.set_layer: the texture is baked into the cached base
    once per size, look and layer; no per-frame cost."""

    def setUp(self):
        QApplication.instance() or QApplication([])
        from nexus.gui.widgets import GradientBackground
        self.bg = GradientBackground()
        self.bg.resize(320, 200)
        self.addCleanup(self.bg.deleteLater)

    def grab(self):
        return self.bg.grab().toImage()

    def test_baked_once(self):
        plain = self.grab()
        real = effects.texture_tile
        with mock.patch.object(effects, 'texture_tile', side_effect=real) as tt:
            self.bg.set_layer(('grain', 'full'))
            textured = self.grab()
            for _ in range(3):
                self.bg.repaint()
                self.grab()
        self.assertEqual(tt.call_count, 1)                   # baked, not painted per frame
        self.assertNotEqual(plain, textured)

    def test_none_restores(self):
        plain = self.grab()
        self.bg.set_layer(('dots', 'full'))
        self.assertNotEqual(self.grab(), plain)
        with mock.patch.object(effects, 'texture_tile') as tt:
            self.bg.set_layer(None)
            self.assertEqual(self.grab(), plain)
            self.bg.set_layer(('dots', 'full'))              # both bases kept: no re-bake
            self.grab()
        tt.assert_not_called()

    def test_off_and_snow_paint_plain(self):
        plain = self.grab()
        for layer in (('grain', 'off'), ('snow', 'subtle'), ('none', 'full')):
            self.bg.set_layer(layer)
            self.assertEqual(self.grab(), plain, layer)

    def test_set_layer_same_value_no_update(self):
        self.bg.set_layer(('tint', 'subtle'))
        with mock.patch.object(self.bg, 'update') as up:
            self.bg.set_layer(('tint', 'subtle'))
        up.assert_not_called()


@unittest.skipIf(nx is None, "PyQt6 not available")
class Window(_RibbonWindow):
    """The window's say-so (_sync_effects, fed by _sync_event): the event's
    texture on desktop Home and in Theatre, plain elsewhere; the cover screen
    while the event is worn. Showroom and Poster from the test fixture."""
    FIXTURE = os.path.join(os.path.dirname(__file__), 'fixtures', 'events')

    def setUp(self):
        from nexus import events as events_mod
        from nexus.gui import theme
        super().setUp()
        self.theme = theme
        cat = events_mod.catalogue(self.FIXTURE)
        for name in ('THEMES', 'PRESETS', 'EVENT_LOOKS'):
            p = mock.patch.dict(getattr(theme, name))
            p.start()
            self.addCleanup(p.stop)
        theme.register_event_looks(cat)
        self.win._events_cat = cat
        self.win.prefs.events = events_mod.clean_events(None)
        old = art.ArtCache.screen
        self.addCleanup(lambda: setattr(art.ArtCache, 'screen', old))
        self.addCleanup(lambda: theme.EVENT.update(key=None, knobs={}))

    def wear(self, look):
        self.win.set_appearance({**self.win.prefs.appearance, **self.theme.PRESETS[look][1]},
                                save=False)
        QApplication.processEvents()

    def own(self):
        self.win.set_appearance({**self.win.prefs.appearance, 'theme': 'moon', 'accent': 'iris',
                                 'partner': 'none', 'glow': 'subtle', 'corners': 'round',
                                 'snow': False}, save=False)
        QApplication.processEvents()

    def test_showroom_and_poster_texture_home_and_theatre_only(self):
        w = self.win
        for look in ('showroom-test', 'poster-test'):
            w.go(w.HOME)
            self.wear(look)
            self.assertEqual(w.background.layer, ('grain', 'subtle'), look)
            self.assertEqual(art.ArtCache.screen, 0.25)            # cover_screen subtle
            w.go(w.LIBRARY)
            self.assertIsNone(w.background.layer, look)            # other pages: plain
            w.set_theatre(True)
            QApplication.processEvents()
            self.assertEqual(w.background.layer, ('grain', 'subtle'), look)
            w.set_theatre(False)
            QApplication.processEvents()
            w.go(w.HOME)
            self.assertEqual(w.background.layer, ('grain', 'subtle'), look)
        self.own()
        self.assertIsNone(w.background.layer)
        self.assertIsNone(art.ArtCache.screen)

    def test_japanese_kickers_only_while_worn_and_jp_accents_on(self):
        import dataclasses
        from nexus.gui.shelves import ShelfRow
        ev = dataclasses.replace(self.win._events_cat[0], jp={'kicker': "ショー", 'resume': "つづき"})
        self.win._events_cat = [ev]
        row = ShelfRow("Continue", 150)
        row.mark_resume()
        row.setParent(self.win)
        self.assertEqual(self.theme.EVENT['jp'], {})
        self.wear('showroom-test')
        self.assertEqual(self.theme.EVENT['jp'], {'kicker': "ショー", 'resume': "つづき"})
        self.assertEqual(row.kicker.text(), "つづき")
        self.win.set_event_knobs(ev.key, {'jp_accents': False})       # the knob off
        self.assertEqual(self.theme.EVENT['jp'], {})
        self.assertTrue(row.kicker.isHidden())
        self.win.set_event_knobs(ev.key, {'jp_accents': True})
        self.assertFalse(row.kicker.isHidden())
        self.own()                                                      # the event not worn
        self.assertEqual(self.theme.EVENT['jp'], {})
        self.assertTrue(row.kicker.isHidden())

    def test_knobs_change_without_restyle(self):
        w = self.win
        w.go(w.HOME)
        self.wear('showroom-test')
        with mock.patch.object(w.restyler, 'restyle') as restyle:
            w.set_event_knobs('showtime-test', {'background_strength': 'full'})
            self.assertEqual(w.background.layer, ('grain', 'full'))
            w.set_event_knobs('showtime-test', {'background_strength': 'off'})
            self.assertIsNone(w.background.layer)
            w.set_event_knobs('showtime-test', {'background_strength': 'subtle',
                                                'cover_screen': 'off'})
            self.assertIsNone(art.ArtCache.screen)
            self.assertEqual(w.background.layer, ('grain', 'subtle'))
        restyle.assert_not_called()

    def test_motion_glow_and_contrast(self):
        w = self.win
        w.go(w.HOME)
        with mock.patch.object(motion_mod, 'MOTION', False):
            self.wear('poster-test')
            self.assertEqual(w._bg_mode, 'still')                  # reduced/off: a still frame
            self.assertEqual(w.background.layer, ('grain', 'subtle'))
        for look in ({'glow': 0.0}, {'contrast': True}):
            with mock.patch.dict(LOOK, look):
                w._sync_effects()
                self.assertIsNone(w.background.layer, look)
        w._sync_effects()
        self.assertEqual(w.background.layer, ('grain', 'subtle'))

    def test_screen_change_reasks_the_art(self):
        w = self.win
        w.go(w.HOME)
        self.wear('showroom-test')
        with mock.patch.object(art.ART, 'set_screen', wraps=art.ART.set_screen) as ss:
            w.set_event_knobs('showtime-test', {'cover_screen': 'off'})
        ss.assert_called_with(None)
        self.assertIsNone(w.details.hero._keys['art'] and w.details.hero._keys['art'][-1])

    def test_screen_change_touches_library_cards_only(self):
        from nexus.gui.tiles import _Card
        from nexus.gui.mosaic import _Mosaic
        w = self.win
        self.wear('showroom-test')                         # screen 0.25
        w.go(w.LIBRARY)
        QApplication.processEvents()
        lib = w.page_widget(w.LIBRARY)
        cards = lib.findChildren(_Card)
        from PyQt6.QtWidgets import QWidget
        mosaics = [m for m in lib.findChildren(QWidget) if isinstance(m, _Mosaic)]
        for m in mosaics:
            m._asked.add(('x',))
        with mock.patch.object(QApplication, 'allWidgets', side_effect=AssertionError('walked')), \
                mock.patch.object(_Card, '_art_reset', autospec=True) as reset:
            w.set_event_knobs('showtime-test', {'cover_screen': 'off'})   # no restyle path
        self.assertIsNone(art.ArtCache.screen)
        self.assertTrue(cards or mosaics)
        self.assertEqual(reset.call_count, len(cards))
        self.assertTrue(all(not m._asked for m in mosaics))

    # ---- w-225: Theatre's pressed record ----
    def sync_worker(self):
        from nexus.gui import widgets
        p = mock.patch.object(widgets, 'in_thread', side_effect=lambda fn, cb: cb(fn(), None))
        p.start()
        self.addCleanup(p.stop)

    def theatre(self, layout):
        self.win._apply_controls({'theatre_layout': layout})
        self.win.set_theatre(True)
        QApplication.processEvents()
        t = self.win._record._resize_timer             # the debounced re-render after full screen
        if t.isActive():
            t.stop()
            t.timeout.emit()

    def test_desktop_never_gets_record(self):
        w = self.win
        self.sync_worker()
        for look in ('showroom-test', 'poster-test'):
            w.go(w.HOME)
            self.wear(look)
            for page in (w.HOME, w.LIBRARY, w.HOME):
                w.go(page)
                QApplication.processEvents()
                self.assertIsNone(w.background.record, (look, page))
            w.set_theatre(True)
            QApplication.processEvents()
            self.assertIsNotNone(w.background.record, look)
            w.set_theatre(False)
            QApplication.processEvents()
            self.assertIsNone(w.background.record, look)

    def test_ribbon_sets_the_sun_tabs_the_record_to_the_right(self):
        w = self.win
        self.sync_worker()
        self.wear('showroom-test')
        self.theatre('ribbon')
        bw = w.background.width()
        rect = w.background.record[1]
        self.assertAlmostEqual(rect.center().x(), bw / 2, delta=2)
        self.assertAlmostEqual(rect.center().y(),
                               w.background.height() - w.hints.sizeHint().height(), delta=2)
        w._apply_controls({'theatre_layout': 'tabs'})
        QApplication.processEvents()
        self.assertGreater(w.background.record[1].center().x(), bw * 0.6)

    def test_tabs_dims_the_spotlight_art_while_the_record_shows(self):
        w = self.win
        self.sync_worker()
        self.wear('showroom-test')
        self.theatre('tabs')
        self.assertEqual(w.theatre.art_alpha, w.RECORD_TABS_ART)
        self.assertLess(w.theatre.art_alpha, 1.0)
        w._apply_controls({'theatre_layout': 'ribbon'})
        self.assertEqual(w.theatre.art_alpha, 1.0)
        w._apply_controls({'theatre_layout': 'tabs'})
        w.set_event_knobs('showtime-test', {'theatre_bg': 'none'})
        self.assertEqual(w.theatre.art_alpha, 1.0)

    def test_a_light_look_dims_the_art_on_the_right_only(self):
        from PyQt6.QtGui import QPixmap
        w = self.win
        self.sync_worker()
        self.wear('showroom-test')
        self.theatre('tabs')
        th = w.theatre
        self.assertEqual(th._art_dim(), w.RECORD_TABS_ART)
        self.assertFalse(th.wordmark.on_art and LOOK['light'])
        self.wear('poster-test')
        self.assertTrue(LOOK['light'])
        self.assertEqual(th._art_dim(), 1.0)
        frame = QPixmap(1000, 600)
        frame.fill(QColor('#404040'))
        img = th._masked(frame, 1000, 600).toImage()
        self.assertEqual(img.pixelColor(100, 100).alpha(), 255)          # under the white text
        self.assertAlmostEqual(img.pixelColor(950, 100).alphaF(), w.RECORD_TABS_ART, delta=0.02)
        self.assertLess(img.pixelColor(100, 380).alphaF(), 0.25)         # behind the shelf title

    def test_follows_focus_with_the_fade(self):
        from nexus.gui.art import art_source, HERO_KINDS
        from nexus.gui.theme import MS
        w = self.win
        self.sync_worker()
        self.wear('showroom-test')
        self.theatre('ribbon')
        g = w._games[1]
        with mock.patch.object(motion_mod, 'MOTION', True), \
                mock.patch.object(motion_mod, 'level', return_value='full'), \
                mock.patch.object(w._record, 'show', wraps=w._record.show) as show:
            w.theatre.focus_game.emit(g)
        self.assertEqual(show.call_args.args[0], art_source(g, HERO_KINDS)[0])
        self.assertEqual(show.call_args.kwargs['fade_ms'], MS['record'])
        with mock.patch.object(w._record, 'show', wraps=w._record.show) as show:
            w.theatre.focus_game.emit(w._games[0])         # the tests' NEXUS_NO_MOTION
        self.assertEqual(show.call_args.kwargs['fade_ms'], 0)

    def test_knob_glow_contrast_and_own_look_clear_it(self):
        w = self.win
        self.sync_worker()
        self.wear('showroom-test')
        self.theatre('ribbon')
        self.assertIsNotNone(w.background.record)
        w.set_event_knobs('showtime-test', {'theatre_bg': 'none'})
        self.assertIsNone(w.background.record)
        w.set_event_knobs('showtime-test', {'theatre_bg': 'record'})
        self.assertIsNotNone(w.background.record)
        for look in ({'glow': 0.0}, {'contrast': True}):
            with mock.patch.dict(LOOK, look):
                w._sync_effects()
                self.assertIsNone(w.background.record, look)
        w._sync_effects()
        self.assertIsNotNone(w.background.record)
        self.own()
        self.assertIsNone(w.background.record)

    def test_inks_are_the_looks_accent_and_partner(self):
        from nexus.gui.theme import GRAD, P
        w = self.win
        self.sync_worker()
        self.wear('poster-test')
        self.theatre('ribbon')
        self.assertEqual(set(w._record._args[2]), {QColor(P['accent']).name(),
                                                   QColor(GRAD['dusk'][1]).name()})
        self.assertEqual(QColor(P['accent']).name(), '#a94512')

    def test_wordmark_and_fonts_follow_the_event(self):
        from nexus.gui.topbar import Wordmark
        th = self.theme
        saved = (th.FONTS.display, th.FONTS.jp)
        self.addCleanup(lambda: (setattr(th.FONTS, 'display', saved[0]),
                                 setattr(th.FONTS, 'jp', saved[1])))
        w = self.win
        marks = w.findChildren(Wordmark)
        self.assertTrue(marks)
        self.wear('showroom-test')
        self.assertEqual({m.logo for m in marks}, {'vertical'})       # the fixture's logo C
        self.assertEqual(th.FONTS.jp, th.JP_FAMILY)
        with mock.patch.object(w.restyler, 'restyle') as restyle:
            w.set_event_knobs('showtime-test', {'logo': 'default'})   # w-238: only its own or neutral
        restyle.assert_not_called()
        self.assertEqual({m.logo for m in marks}, {'default'})
        w.set_event_knobs('showtime-test', {'logo': 'vertical'})
        self.assertEqual({m.logo for m in marks}, {'vertical'})
        self.own()
        self.assertEqual({m.logo for m in marks}, {'default'})
        self.assertEqual((th.FONTS.display, th.FONTS.jp), (th.FONTS.ui, th.FONTS.ui))

    def test_snow_is_still_its_own_layer(self):
        w = self.win
        w.go(w.HOME)
        self.wear('festive')                         # background = snow: the SnowLayer, not a bake
        self.assertTrue(w._snow_stage.isVisible())
        self.assertIsNone(w.background.layer)


def widgets_budget():
    from nexus.gui.widgets import RecordBackdrop
    return RecordBackdrop.BUDGET


INKS = ('#e8692c', '#e8b23a')            # Showroom accent and partner
FIELD = '#b84a18'


def _grey(v, w=200, h=120):
    img = QImage(w, h, QImage.Format.Format_RGB32)
    img.fill(QColor(v, v, v))
    return img


@unittest.skipIf(nx is None, "PyQt6 not available")
class Record(unittest.TestCase):
    """effects.record_image (w-225): the focused art pressed into grooves in
    two inks, a sun label in the field colour, clear outside the disc."""

    def setUp(self):
        QApplication.instance() or QApplication([])

    def inks_in_disc(self, img):
        """The colours inside the disc, away from the label and the edge."""
        s = img.width()
        seen = {}
        for y in range(0, s, 3):
            for x in range(0, s, 3):
                d = ((x - s / 2) ** 2 + (y - s / 2) ** 2) ** 0.5
                if s * 0.22 < d < s * 0.46:
                    c = img.pixelColor(x, y).name()
                    seen[c] = seen.get(c, 0) + 1
        return seen

    def test_size_format_and_clear_outside(self):
        img = effects.record_image(_grey(200), 240, INKS, FIELD)
        self.assertIsInstance(img, QImage)
        self.assertEqual((img.width(), img.height()), (240, 240))
        self.assertTrue(img.hasAlphaChannel())
        for x, y in ((0, 0), (239, 0), (0, 239), (239, 239)):
            self.assertEqual(img.pixelColor(x, y).alpha(), 0)

    def test_two_inks_only(self):
        seen = self.inks_in_disc(effects.record_image(_grey(140), 240, INKS, FIELD))
        self.assertEqual(set(seen), {QColor(c).name() for c in INKS})

    def test_light_art_lighter_ink_dark_art_darker_ink(self):
        """Art half pale, half dark: the pale half takes the lighter ink."""
        art = _grey(235, 240, 240)
        from PyQt6.QtGui import QPainter
        pt = QPainter(art)
        pt.fillRect(120, 0, 120, 240, QColor(25, 25, 25))
        pt.end()
        img = effects.record_image(art, 240, INKS, FIELD)

        def most(x0, x1):
            seen = {}
            for y in range(20, 220, 2):
                for x in range(x0, x1, 2):
                    c = img.pixelColor(x, y)
                    if c.alpha() == 255 and c.name() != FIELD:
                        seen[c.name()] = seen.get(c.name(), 0) + 1
            return max(seen, key=seen.get)
        self.assertEqual(most(10, 70), '#e8b23a')          # the lighter ink
        self.assertEqual(most(170, 230), '#e8692c')

    def test_mid_art_is_pressed_into_grooves(self):
        """Mid tones split into rings: both inks, alternating along a radius."""
        img = effects.record_image(_grey(150), 240, INKS, FIELD)
        row = [img.pixelColor(x, 120).name() for x in range(125, 230)]
        changes = sum(1 for a, b in zip(row, row[1:]) if a != b)
        self.assertGreater(changes, 6)

    def test_flat_art_still_reads_as_a_record(self):
        """Art that is one flat colour still shows grooves (the levels are
        set from the art's own mean)."""
        for v in (60, 200):
            seen = self.inks_in_disc(effects.record_image(_grey(v), 240, INKS, FIELD))
            self.assertEqual(len(seen), 2, v)

    def test_sun_label_in_the_field(self):
        img = effects.record_image(_grey(150), 240, INKS, FIELD)
        self.assertEqual(img.pixelColor(120 + 30, 120).name(), FIELD)
        lab = effects.record_image(_grey(150), 240, INKS, FIELD, label=0.2)
        self.assertNotEqual(lab.pixelColor(120 + 30, 120).name(), FIELD)

    def test_no_art_is_plain_grooves(self):
        img = effects.record_image(None, 160, INKS, FIELD)
        self.assertEqual(img.width(), 160)
        self.assertEqual(len(self.inks_in_disc(img)), 2)

    def test_crop_and_dpr(self):
        img = effects.record_image(_grey(150), 240, INKS, FIELD, crop_h=130, dpr=2.0)
        self.assertEqual((img.width(), img.height()), (240, 130))
        self.assertEqual(img.devicePixelRatio(), 2.0)

    def test_place(self):
        """Ribbon: the centre on the horizon (the hint bar's top), mid-width;
        Tabs (C Record): to the right, never past the window's top."""
        r = effects.record_place('ribbon', 1920, 1080, 1020)
        self.assertAlmostEqual(r.center().x(), 960, delta=1)
        self.assertAlmostEqual(r.center().y(), 1020, delta=1)
        self.assertEqual(r.width(), r.height())
        t = effects.record_place('tabs', 1920, 1080, 1020)
        self.assertGreater(t.center().x(), 1920 * 0.6)
        self.assertGreaterEqual(t.top(), 0)
        self.assertEqual(t.width(), t.height())
        self.assertIsNone(effects.record_place('ribbon', 0, 0, 0))


@unittest.skipIf(nx is None, "PyQt6 not available")
class Backdrop(unittest.TestCase):
    """RecordBackdrop + GradientBackground.set_record (w-225): rendered on the
    worker (QImage only), an LRU of 8, a cross-fade of anim_ms(MS['record'],
    'fade') with no spin and no timer, two cached draws per paint."""

    def setUp(self):
        import tempfile
        from nexus.gui import widgets
        QApplication.instance() or QApplication([])
        self.widgets = widgets
        self.bg = widgets.GradientBackground()
        self.bg.resize(640, 360)
        self.bg.show()
        QApplication.processEvents()
        self.addCleanup(self.bg.deleteLater)
        self.addCleanup(self.bg.close)
        self.rb = widgets.RecordBackdrop(self.bg)
        self.jobs = []
        p = mock.patch.object(widgets, 'in_thread',
                              side_effect=lambda fn, cb: self.jobs.append((fn, cb)))
        p.start()
        self.addCleanup(p.stop)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.paths = []
        for i in range(10):
            path = os.path.join(self.tmp.name, f'a{i}.png')
            _grey(20 + i * 20, 64, 36).save(path)
            self.paths.append(path)

    def run_jobs(self):
        jobs, self.jobs = self.jobs, []
        for fn, cb in jobs:
            cb(fn(), None)
        return len(jobs)

    def show(self, i, mode='ribbon', fade=0):
        self.rb.show(self.paths[i], mode, INKS, FIELD, foot=30, fade_ms=fade)

    def test_rendered_on_the_worker_as_a_qimage(self):
        self.show(0)
        self.assertIsNone(self.bg.record)                    # nothing until the worker is done
        fn, _cb = self.jobs[0]
        self.assertIsInstance(fn(), QImage)
        self.run_jobs()
        img, rect = self.bg.record
        self.assertIsInstance(img, QImage)
        self.assertEqual(rect, effects.record_place('ribbon', 640, 360, 330))

    def test_tabs_mode_places_record(self):
        self.show(0, mode='tabs')
        self.run_jobs()
        self.assertEqual(self.bg.record[1], effects.record_place('tabs', 640, 360, 330))
        self.assertGreater(self.bg.record[1].center().x(), 640 * 0.6)

    def test_only_the_visible_part_is_rendered(self):
        self.show(0)
        self.run_jobs()
        img, rect = self.bg.record
        self.assertEqual(img.height(), 360 - rect.top())     # below the bottom edge: not drawn

    def test_cache_is_capped_by_bytes(self):
        """The LRU holds what fits in BUDGET bytes (sizeInBytes), oldest out."""
        for i in range(4):
            self.show(i)
            self.run_jobs()
        each = next(iter(self.rb._lru.values())).sizeInBytes()
        self.rb.BUDGET = int(each * 2.5)                     # room for two
        self.show(4)
        self.run_jobs()
        self.assertEqual(len(self.rb._lru), 2)
        self.assertLessEqual(sum(i.sizeInBytes() for i in self.rb._lru.values()), self.rb.BUDGET)
        self.show(4)                                         # kept: no worker, at once
        self.assertEqual(self.run_jobs(), 0)
        self.show(0)                                         # the oldest went
        self.assertEqual(self.run_jobs(), 1)
        self.assertEqual(widgets_budget(), 48 << 20)

    def test_a_late_result_is_kept_but_not_shown(self):
        self.show(0)
        self.show(1)
        self.run_jobs()
        self.assertEqual(len(self.rb._lru), 2)
        self.assertEqual(self.bg.record[0], self.rb._lru[self.rb._want])

    def test_cross_fade_then_nothing_runs(self):
        from nexus.gui.theme import MS
        with mock.patch.object(motion_mod, 'MOTION', True), \
                mock.patch.object(motion_mod, 'level', return_value='full'):
            ms = motion_mod.anim_ms(MS['record'], 'fade')
            self.assertEqual(ms, 300)
            self.show(0, fade=ms)
            self.run_jobs()
            self.show(1, fade=ms)
            self.run_jobs()
            anim = self.bg._rec_anim
            self.assertEqual(anim.duration(), 300)
            self.assertIsNotNone(self.bg._rec_old)           # the old record fades out under it
            anim.setCurrentTime(300)
            QApplication.processEvents()
        self.assertIsNone(self.bg._rec_old)
        from PyQt6.QtCore import QAbstractAnimation, QTimer
        self.assertNotEqual(anim.state(), QAbstractAnimation.State.Running)
        self.assertFalse([t for t in self.bg.findChildren(QTimer) if t.isActive()])

    def test_reduced_or_off_switches_at_once(self):
        self.show(0)
        self.run_jobs()
        self.show(1, fade=0)
        self.run_jobs()
        self.assertIsNone(self.bg._rec_old)
        self.assertEqual(self.bg._rec_t, 1.0)

    def test_paint_is_two_cached_draws(self):
        """Mid-fade, a paint draws the two kept images and renders nothing."""
        from PyQt6.QtGui import QPainter
        self.show(0)
        self.run_jobs()
        self.show(1, fade=300)
        self.run_jobs()
        self.bg._rec_step(0.5)
        real = QPainter.drawImage
        calls = []

        def spy(pt, *a):
            calls.append(a)
            return real(pt, *a)
        with mock.patch.object(effects, 'record_image', side_effect=AssertionError('rendered')), \
                mock.patch.object(QPainter, 'drawImage', spy):
            self.bg.grab()
        self.assertEqual(len(calls), 2)

    def test_same_record_again_changes_nothing(self):
        self.show(0)
        self.run_jobs()
        with mock.patch.object(self.bg, 'update') as up:
            self.show(0, fade=300)
        up.assert_not_called()
        self.assertIsNone(self.bg._rec_old)

    def test_clear(self):
        self.show(0)
        self.run_jobs()
        self.rb.clear()
        self.assertIsNone(self.bg.record)
        self.assertIsNone(self.bg._rec_old)

    def test_resize_renders_for_the_new_size(self):
        """A burst of resizes queues one render, after RESIZE_MS; the old
        record stays up meanwhile."""
        self.show(0)
        self.run_jobs()
        old = self.bg.record
        for w in (700, 740, 800):
            self.bg.resize(w, 450)
            QApplication.processEvents()
        self.assertEqual(self.jobs, [])                      # debounced
        self.assertIs(self.bg.record, old)
        timer = self.rb._resize_timer
        self.assertTrue(timer.isActive() and timer.isSingleShot())
        self.assertEqual(timer.interval(), 150)
        self.assertIs(timer.parent(), self.rb)
        timer.stop()
        timer.timeout.emit()
        self.assertEqual(self.bg.record, old)                # still up until the render lands
        self.assertEqual(self.run_jobs(), 1)
        self.assertEqual(self.bg.record[1], effects.record_place('ribbon', 800, 450, 420))

    def test_a_missing_file_shows_grooves(self):
        self.rb.show(os.path.join(self.tmp.name, 'gone.png'), 'ribbon', INKS, FIELD,
                     foot=30, fade_ms=0)
        self.run_jobs()
        self.assertIsNotNone(self.bg.record)


if __name__ == '__main__':
    unittest.main()
