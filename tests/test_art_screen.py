"""w-223 art passes: the subtle cover screen (a 45° dot tile, multiplied) on
covers decoded through ArtCache and on the details hero. Offscreen."""

import tempfile
import unittest
from pathlib import Path
from unittest import mock

import tests.sandbox  # noqa: E402,F401  (HOME -> a temp dir; before any nexus import)

try:
    from test_gui_layout import nx
except ImportError:             # run as tests.<module>
    from tests.test_gui_layout import nx

if nx is not None:
    from PyQt6.QtGui import QColor, QImage
    from PyQt6.QtWidgets import QApplication
    from nexus.gui import art, effects


def _flat(w, h, rgb=(200, 160, 120)) -> 'QImage':
    img = QImage(w, h, QImage.Format.Format_RGB32)
    img.fill(QColor(*rgb))
    return img


def _stats(img):
    """(mean, min) of the red channel."""
    vals = [QColor(img.pixel(x, y)).red() for y in range(img.height()) for x in range(img.width())]
    return sum(vals) / len(vals), min(vals)


@unittest.skipIf(nx is None, "PyQt6 not available")
class Pass(unittest.TestCase):
    def test_off_is_identity(self):
        img = _flat(32, 32)
        self.assertIs(effects.screen_image(img, None), img)
        self.assertIs(effects.screen_image(img, 0), img)

    def test_subtle_darkens_about_a_quarter(self):
        out = effects.screen_image(_flat(64, 64), 0.25)
        self.assertEqual((out.width(), out.height()), (64, 64))
        mean, low = _stats(out)
        self.assertAlmostEqual(low / 200, 0.75, delta=0.03)       # a dot's core: -25 %
        self.assertTrue(0.80 * 200 < mean < 0.97 * 200, mean)      # covers stay readable
        x, y = next((x, y) for y in range(64) for x in range(64)
                    if QColor(out.pixel(x, y)).red() > 196)
        self.assertGreater(QColor(out.pixel(x, y)).red(), 196)     # paper between dots

    def test_strength_scales(self):
        m1, _ = _stats(effects.screen_image(_flat(64, 64), 0.25))
        m2, low2 = _stats(effects.screen_image(_flat(64, 64), 0.5))
        self.assertLess(m2, m1)
        self.assertAlmostEqual(low2 / 200, 0.5, delta=0.03)

    def test_grey_and_alpha_sources(self):
        grey = _flat(16, 16).convertToFormat(QImage.Format.Format_Grayscale8)
        self.assertFalse(effects.screen_image(grey, 0.25).isNull())
        argb = QImage(16, 16, QImage.Format.Format_ARGB32)
        argb.fill(QColor(200, 160, 120, 255))
        argb.setPixelColor(0, 0, QColor(0, 0, 0, 0))
        out = effects.screen_image(argb, 0.25)
        self.assertFalse(out.isNull())
        self.assertEqual(out.pixelColor(0, 0).alpha(), 0)         # transparency kept
        self.assertEqual(out.pixelColor(8, 3).alpha(), 255)


class _ArtDir(unittest.TestCase):
    def setUp(self):
        QApplication.instance() or QApplication([])
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.big = self.dir / 'cover.png'
        import random                              # noisy: the PNG passes THUMB_MIN_BYTES
        data = random.Random(5).randbytes(300 * 450 * 3)
        img = QImage(data, 300, 450, 900, QImage.Format.Format_RGB888).copy()
        img.save(str(self.big))
        self.assertGreater(self.big.stat().st_size, art.THUMB_MIN_BYTES)
        self.cache = art.ArtCache()
        self.cache.thumbs = self.dir / 'thumbs'
        old = art.ArtCache.screen
        self.addCleanup(lambda: setattr(art.ArtCache, 'screen', old))
        art.ArtCache.screen = None

    def decode(self, key):
        got = []
        sync = lambda fn, cb: cb(fn(), None)             # noqa: E731  the worker, inline
        with mock.patch.object(art, 'in_thread', sync):
            self.cache.request_key(key, got.append)
        return got[0]


@unittest.skipIf(nx is None, "PyQt6 not available")
class Cache(_ArtDir):
    def test_key_includes_screen_and_keeps_old_slots(self):
        k0 = self.cache.key(str(self.big), 60, 90)
        self.assertEqual(len(k0), 8)
        self.assertIsNone(k0[7])
        self.cache.set_screen(0.25)
        k1 = self.cache.key(str(self.big), 60, 90)
        self.assertEqual(k1[:7], k0[:7])                 # path, mtime, w, h, radius, grey, dpr
        self.assertEqual(k1[7], 0.25)
        self.cache.set_screen(None)
        self.assertEqual(self.cache.key(str(self.big), 60, 90), k0)

    def test_disk_thumb_stays_unscreened(self):
        self.cache.set_screen(0.25)
        key = self.cache.key(str(self.big), 60, 90)
        pm = self.decode(key)
        self.assertIsNotNone(pm)
        thumbs = list((self.dir / 'thumbs').glob('*.png'))
        self.assertEqual(len(thumbs), 1)
        clean = art.cover_image(str(self.big), pm.width(), pm.height())
        self.assertEqual(QImage(str(thumbs[0])).convertToFormat(QImage.Format.Format_RGB32),
                         clean.convertToFormat(QImage.Format.Format_RGB32))
        self.assertNotEqual(pm.toImage().convertToFormat(QImage.Format.Format_RGB32),
                            clean.convertToFormat(QImage.Format.Format_RGB32))

    def test_toggle_misses_cache(self):
        key = self.cache.key(str(self.big), 60, 90)
        self.assertIsNotNone(self.decode(key))
        self.assertIsNotNone(self.cache.get(key))
        self.assertTrue(self.cache.set_screen(0.25))        # changed
        self.assertFalse(self.cache.set_screen(0.25))       # same again: no change
        self.assertIsNone(self.cache.get(key))              # a key held from before: the new look
        self.assertIsNone(self.cache.get(self.cache.key(str(self.big), 60, 90)))
        self.cache.set_screen(None)
        self.assertIsNone(self.cache.get(key))              # the old look's decodes were dropped

    def test_set_screen_drops_other_looks(self):
        key = self.cache.key(str(self.big), 60, 90)
        self.decode(key)
        self.assertGreater(self.cache.used, 0)
        self.cache.set_screen(0.25)
        self.assertEqual((self.cache.pix, self.cache.used), ({}, 0))
        self.decode(self.cache.key(str(self.big), 60, 90))
        self.assertEqual([k[7] for k in self.cache.pix], [0.25])

    def test_late_decode_of_old_look_not_kept(self):
        key = self.cache.key(str(self.big), 60, 90)          # asked for without a screen
        got, pending = [], []
        with mock.patch.object(art, 'in_thread', lambda fn, cb: pending.append((fn, cb))):
            self.cache.request_key(key, got.append)
        self.cache.set_screen(0.25)                          # the look changes meanwhile
        fn, cb = pending[0]
        cb(fn(), None)
        self.assertEqual(len(got), 1)                        # the caller still hears back
        self.assertEqual((self.cache.pix, self.cache.used), ({}, 0))

    def test_avatar_request_is_never_screened(self):
        # request()/peek() serve avatars, icons and screenshots: no screen unless asked.
        self.cache.set_screen(0.25)
        got = []
        seen = []
        real = effects.screen_image
        sync = lambda fn, cb: cb(fn(), None)             # noqa: E731
        with mock.patch.object(art, 'in_thread', sync), \
                mock.patch.object(effects, 'screen_image',
                                  lambda img, st, **kw: seen.append(st) or real(img, st, **kw)):
            self.cache.request(str(self.big), 40, 40, got.append)
        self.assertEqual(seen, [])
        clean = art.thumb_image(str(self.big), self.big.stat().st_mtime, got[0].width(),
                                got[0].height(), False, self.dir / 'thumbs')
        self.assertEqual(got[0].toImage().convertToFormat(QImage.Format.Format_RGB32),
                         clean.convertToFormat(QImage.Format.Format_RGB32))
        self.assertIsNotNone(self.cache.peek(str(self.big), 40, 40))
        self.cache.set_screen(None)                      # a look change keeps it
        self.assertIsNotNone(self.cache.peek(str(self.big), 40, 40))

    def test_worker_gets_only_qimage(self):
        seen = []
        real = effects.screen_image

        def spy(img, strength, **kw):
            seen.append(type(img))
            return real(img, strength, **kw)
        self.cache.set_screen(0.25)
        with mock.patch.object(effects, 'screen_image', spy):
            self.decode(self.cache.key(str(self.big), 60, 90))
        self.assertEqual(seen, [QImage])


@unittest.skipIf(nx is None, "PyQt6 not available")
class GamePictures(_ArtDir):
    """Deals, the Wishlist rows, news, installs and downloads wear the cover
    screen too, and change with the look when they are painted next."""

    def setUp(self):
        super().setUp()
        sync = lambda fn, cb: cb(fn(), None)             # noqa: E731
        for p in (mock.patch.object(art, 'in_thread', sync), mock.patch.object(art, 'ART', self.cache)):
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(setattr, art.ArtCache, 'screen', None)

    def follows(self, w, module):
        """`w` shows `big`: plain, then screened, then plain again, by painting alone."""
        self.addCleanup(w.deleteLater)
        with mock.patch.object(module, 'ART', self.cache):
            w.grab()                                     # laid out: its size is settled
            w._path = str(self.big)
            w._decode()
            plain = w._pm.toImage()
            self.cache.set_screen(0.25)
            w.grab()
            self.assertNotEqual(w._pm.toImage(), plain)
            self.assertEqual(w._worn, 0.25)
            self.cache.set_screen(None)
            w.grab()
            self.assertEqual(w._pm.toImage(), plain)

    def test_deal_art(self):
        from nexus.gui import deals
        self.follows(deals.DealArt(120, 56, 4), deals)

    def test_news_pictures(self):
        from nexus.gui import newspage
        images = lambda item: (None, None)               # noqa: E731
        self.follows(newspage.NewsArt({}, 120, 56, 4, images), newspage)
        lead = newspage.NewsFeature(images)
        lead.resize(400, lead.H)
        self.follows(lead, newspage)

    def test_the_deal_of_the_day(self):
        from nexus.gui import deal_spotlight
        w = deal_spotlight.DealSpotlight()
        w.resize(400, w.H)
        self.follows(w, deal_spotlight)

    def test_a_download_cards_cover(self):
        from nexus.gui import pipeline_view
        w = pipeline_view.CardArt(size=(60, 90))
        self.addCleanup(w.deleteLater)
        with mock.patch.object(art, 'art_lookup', return_value=(str(self.big), None, None)):
            w.set_game("Ona", {'slug': 'ona'})
            plain = w._pm.toImage()
            self.cache.set_screen(0.25)
            w.grab()
        self.assertNotEqual(w._pm.toImage(), plain)

    def test_a_wishlist_row_is_deal_art(self):
        from nexus.gui import dashboard, deals
        row = dashboard.game_row({'title': "Ona"}, [], lambda: None)
        self.addCleanup(row.deleteLater)
        self.assertIsNotNone(row.findChild(deals.DealArt))

    def test_a_picture_not_there_yet_is_left_alone(self):
        from nexus.gui import deals
        w = deals.DealArt(120, 56, 4)
        self.addCleanup(w.deleteLater)
        self.cache.set_screen(0.25)
        w.grab()
        self.assertIsNone(w._pm)


@unittest.skipIf(nx is None, "PyQt6 not available")
class Hero(_ArtDir):
    def test_details_hero_key_follows_look(self):
        from nexus.gui.details import HeroBanner
        hero = HeroBanner()
        hero.resize(640, 200)
        self.addCleanup(hero.deleteLater)
        HeroBanner._RECENT.clear()
        sync = lambda fn, cb: cb(fn(), None)             # noqa: E731
        with mock.patch('nexus.gui.details.in_thread', sync):
            hero._load(str(self.big))
            plain = hero._pm.toImage()
            k0 = hero._keys['art']
            art.ArtCache.screen = 0.25
            hero._load(str(self.big))                    # same file, new look: decoded again
            self.assertNotEqual(hero._keys['art'], k0)
            screened = hero._pm.toImage()
            self.assertNotEqual(plain, screened)
            self.assertLess(_stats(screened.scaled(32, 32))[0], _stats(plain.scaled(32, 32))[0])
            hero._want('logo', str(self.big))            # logos: never screened
            self.assertIsNone(hero._keys['logo'][-1] if len(hero._keys['logo']) > 3 else None)
        art.ArtCache.screen = None


if __name__ == '__main__':
    unittest.main()
