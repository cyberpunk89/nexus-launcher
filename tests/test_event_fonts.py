"""w-225 event fonts: the display face (Oswald, Lexend when it isn't bundled)
and the Japanese subset, loaded lazily and once, only while a worn event
needs them; the subset tool; the licences. Offscreen."""

import shutil
import sys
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
    from PyQt6.QtGui import QFont, QFontDatabase, QFontMetrics
    from PyQt6.QtWidgets import QApplication
    from nexus.gui import theme
    from nexus.gui.theme import FONTS

ROOT = Path(__file__).resolve().parent.parent
FONT_DIR = ROOT / 'assets' / 'fonts'
JP = FONT_DIR / 'noto-sans-jp-subset.ttf'
NEXUS_KANA = 'ネクサス'
SHOWTIME = {'jp_accents': True, 'logo': 'vertical'}
PLAIN = {'jp_accents': False, 'logo': 'default'}

try:
    import fontTools  # noqa: F401
    HAVE_FT = True
except ImportError:
    HAVE_FT = False


def _tool():
    sys.path.insert(0, str(ROOT / 'tools'))
    try:
        import subset_event_fonts
    finally:
        sys.path.pop(0)
    return subset_event_fonts


@unittest.skipIf(nx is None, "PyQt6 not available")
class Load(unittest.TestCase):
    def setUp(self):
        QApplication.instance() or QApplication([])
        saved = (FONTS.display, FONTS.jp)
        self.addCleanup(lambda: (setattr(FONTS, 'display', saved[0]),
                                 setattr(FONTS, 'jp', saved[1])))
        p = mock.patch.dict(theme._EVENT_FONTS, clear=True)
        p.start()
        self.addCleanup(p.stop)

    def spy(self):
        return mock.patch.object(QFontDatabase, 'addApplicationFont',
                                 wraps=QFontDatabase.addApplicationFont)

    def test_no_event_is_the_ui_face_and_loads_nothing(self):
        with self.spy() as add:
            theme.load_event_fonts(None)
        add.assert_not_called()
        self.assertEqual(FONTS.display, FONTS.ui)
        self.assertEqual(FONTS.jp, FONTS.ui)

    def test_missing_oswald_falls_back_to_lexend(self):
        gone = Path(tempfile.gettempdir()) / 'nexus-no-such-oswald.ttf'
        with mock.patch.object(theme, 'OSWALD_TTF', gone), \
                self.assertLogs(theme.log, 'INFO') as logs:
            theme.load_event_fonts(PLAIN)
        self.assertEqual(FONTS.display, FONTS.ui)
        self.assertTrue(any('oswald' in m.lower() for m in logs.output))

    def test_display_face_from_the_file_once(self):
        """A bundled display face is used (here Lexend copied as oswald.ttf,
        standing in until Oswald is bundled), loaded once however often the
        event syncs."""
        with tempfile.TemporaryDirectory() as d:
            fake = Path(d) / 'oswald.ttf'
            shutil.copy(FONT_DIR / 'lexend.ttf', fake)
            with mock.patch.object(theme, 'OSWALD_TTF', fake), self.spy() as add:
                for _ in range(3):
                    theme.load_event_fonts(PLAIN)
            self.assertEqual(FONTS.display, 'Lexend')
            self.assertEqual([c.args[0] for c in add.call_args_list], [str(fake)])

    def test_event_font_field_picks_its_face_else_oswald(self):
        """w-238: an event's `font` names a bundled face (Vespers: Grenze
        Gotisch); a missing or unnamed one is Oswald, as before."""
        theme.load_event_fonts(PLAIN, 'grenze-gotisch')
        self.assertEqual(FONTS.display, 'Grenze Gotisch')
        f = QFont(FONTS.display)
        f.setPixelSize(28)
        self.assertTrue(all(QFontMetrics(f).inFont(ch) for ch in "Nexus 0123456789 days"))
        with mock.patch.object(theme, 'OSWALD_TTF', FONT_DIR / 'lexend.ttf'):
            theme.load_event_fonts(PLAIN)
            self.assertEqual(FONTS.display, 'Lexend')
            with self.assertLogs(theme.log, 'INFO'):
                theme.load_event_fonts(PLAIN, 'no-such-face')
            self.assertEqual(FONTS.display, 'Lexend')
            theme.load_event_fonts(PLAIN, '../lexend')      # not a face name: not read
            self.assertEqual(FONTS.display, 'Lexend')
        theme.load_event_fonts(None, 'grenze-gotisch')      # no event: the UI face
        self.assertEqual(FONTS.display, FONTS.ui)

    def test_jp_subset_only_for_jp_knobs_and_once(self):
        with self.spy() as add:
            theme.load_event_fonts(PLAIN)
            self.assertEqual(FONTS.jp, FONTS.ui)
            self.assertNotIn(str(theme.JP_TTF), [c.args[0] for c in add.call_args_list])
            for knobs in (SHOWTIME, {'jp_accents': False, 'logo': 'seal'}, SHOWTIME):
                theme.load_event_fonts(knobs)
                self.assertEqual(FONTS.jp, theme.JP_FAMILY, knobs)
        self.assertEqual([c.args[0] for c in add.call_args_list].count(str(theme.JP_TTF)), 1)
        theme.load_event_fonts(None)                    # no event: back to the UI face
        self.assertEqual(FONTS.jp, FONTS.ui)

    def test_jp_subset_draws_the_kana(self):
        theme.load_event_fonts(SHOWTIME)
        f = QFont(FONTS.jp)
        f.setPixelSize(24)
        fm = QFontMetrics(f)
        for ch in NEXUS_KANA:
            self.assertTrue(fm.inFont(ch), ch)
            self.assertGreater(fm.horizontalAdvance(ch), 10, ch)

    def test_missing_jp_subset_falls_back(self):
        with mock.patch.object(theme, 'JP_TTF', Path(tempfile.gettempdir()) / 'nope-jp.ttf'):
            theme.load_event_fonts(SHOWTIME)
        self.assertEqual(FONTS.jp, FONTS.ui)


class Assets(unittest.TestCase):
    def test_subset_and_licence_are_bundled(self):
        self.assertTrue(JP.is_file())
        self.assertLess(JP.stat().st_size, 64 * 1024)          # a subset, not the 16 MB face
        ofl = (FONT_DIR / 'OFL-noto-sans-jp.txt').read_text(encoding='utf-8')
        self.assertIn('SIL OPEN FONT LICENSE Version 1.1', ofl)
        self.assertIn('Copyright', ofl)
        self.assertIn('Adobe', ofl)                            # the Noto CJK copyright line

    def test_credits_list_every_bundled_font(self):
        credits = (ROOT / 'docs' / 'CREDITS.md').read_text(encoding='utf-8')
        for ttf in FONT_DIR.glob('*.ttf'):
            self.assertIn(ttf.name, credits)
        for name in ('Lexend', 'Lucide', 'Nerd', 'Noto Sans CJK JP', 'Oswald', 'Grenze Gotisch'):
            self.assertIn(name, credits)
        for ttf in ('oswald.ttf',):                    # not bundled: not listed as a file
            if not (FONT_DIR / ttf).exists():
                self.assertNotIn(f'`{ttf}`', credits)

    def test_pyinstaller_takes_the_whole_assets_tree(self):
        spec = (ROOT / 'packaging' / 'windows' / 'nexus.spec').read_text(encoding='utf-8')
        self.assertIn("(str(ROOT / 'assets'), 'assets')", spec)


@unittest.skipUnless(HAVE_FT, "fontTools not installed")
class Tool(unittest.TestCase):
    def test_glyphs_from_event_files_plus_the_name(self):
        tool = _tool()
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / 'x.toml'
            p.write_text('key = "x"\nname = "X"\nkicker = "開演"\n[[looks]]\nname = "ショー"\n',
                         encoding='utf-8')
            got = tool.glyphs([p])
        for ch in NEXUS_KANA + '開演ショー':
            self.assertIn(ch, got)
        self.assertNotIn('X', got)                     # Latin comes from the UI face

    def test_licence_header_is_the_source_fonts_own_text(self):
        from fontTools.ttLib import TTCollection
        src = Path('/usr/share/fonts/noto-cjk/NotoSansCJK-Regular.ttc')
        if not src.is_file():
            self.skipTest("Noto Sans CJK not installed")
        face = next(f for f in TTCollection(str(src)).fonts
                    if f['name'].getDebugName(1) == 'Noto Sans CJK JP')
        ofl = (FONT_DIR / 'OFL-noto-sans-jp.txt').read_text(encoding='utf-8')
        credits = (ROOT / 'docs' / 'CREDITS.md').read_text(encoding='utf-8')
        for nid in (0, 7):                        # copyright, trademark
            line = face['name'].getDebugName(nid)
            if line:
                self.assertIn(line, ofl, nid)
                self.assertIn(line, credits, nid)
        self.assertTrue(ofl.startswith(face['name'].getDebugName(0)))

    def test_subset_has_the_glyphs_and_its_own_name(self):
        from fontTools.ttLib import TTFont
        f = TTFont(str(JP))
        cmap = f.getBestCmap()
        for ch in NEXUS_KANA:
            self.assertIn(ord(ch), cmap, ch)
        fam = f['name'].getDebugName(1)
        self.assertNotEqual(fam, 'Noto Sans CJK JP')    # never mistaken for the installed face
        self.assertEqual(fam, 'Noto Sans JP Subset')


if __name__ == '__main__':
    unittest.main()
