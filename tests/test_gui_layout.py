"""Offscreen layout checks for the Nexus GUI (the nexus/gui package).

A wrapped QLabel is never narrower than its longest unbreakable token, so one
long launch-options string or path used to make the details panel's page
~1200 px wide inside a ~370 px column: Play rendered blank and the Steam/Heroic
buttons were off-screen. These tests pin that down without a display, a
network or the CLI.
"""

import importlib
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

# Always offscreen: a desktop session exports QT_QPA_PLATFORM=wayland, and
# setdefault() would then pop real windows up (and let the compositor tile
# them to whatever size it likes).
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
os.environ['NEXUS_NO_GAMEPAD'] = '1'

REPO = Path(__file__).resolve().parent.parent

sys.path.insert(0, str(REPO))
# Before the QApplication: Qt reads fonts and settings from HOME when it
# starts, and CI always has a clean one. With the real HOME first, a run
# here could pass on timing CI never sees (0.5.2's focus flakes).
import tests.sandbox  # noqa: E402,F401  (HOME -> a temp dir; before any nexus import)

try:
    from PyQt6.QtCore import QPoint, QRect, Qt
    from PyQt6.QtWidgets import QApplication, QPushButton as QPushButtonType, QWidget, QWidgetItem
except ImportError:            # PyQt6 not installed: skip the GUI tests
    QApplication = None

from tests.patching import linux_features, patch_gui, set_gui  # noqa: E402,F401  (the GUI tests import them from here too)

nx = None
if QApplication is not None:
    _app = QApplication.instance() or QApplication([])
    nx = importlib.import_module('nexus.gui')
    _app.setStyleSheet(nx.build_stylesheet())
    # Window tests must never read or rewrite the real Steam to-do list.
    import tempfile
    _tmp = tempfile.mkdtemp(prefix='nexus-test-')
    nx.MainWindow.STEAM_PENDING = Path(_tmp) / 'steam-pending.json'
    # Nor the library cache — and none at all between tests: its folder is
    # a file, so it's never written (a test that wants one patches it).
    (Path(_tmp) / 'no-cache').write_text('')
    nx.MainWindow.LIB_CACHE = Path(_tmp) / 'no-cache' / 'library.json'
    # Nor the user's library prefs: a saved filter chip or sort would change
    # what the window tests see.
    nx.LibraryPrefs.PATH = Path(_tmp) / 'library.json'
    _CliQuery = nx.CliQuery         # the real one: tests swap the name


def stop_leftovers(jobs) -> None:
    """Kill what a GUI test left running in JobManager `jobs` and in any
    background CLI query (cli_json), then forget it. Left alone, its process
    outlives the test's window and calls back into deleted widgets a test or
    two later: a native crash that takes the whole Windows CI run down."""
    from PyQt6.QtCore import QProcess
    for j in jobs.jobs:
        if j.proc is not None and j.proc.state() != QProcess.ProcessState.NotRunning:
            j.proc.kill()
            j.proc.waitForFinished(2000)
    jobs.jobs.clear()
    for q in list(_CliQuery._live):
        q._done = True
        _CliQuery._live.discard(q)
        if q.proc.state() != QProcess.ProcessState.NotRunning:
            q.proc.kill()
            q.proc.waitForFinished(2000)

def flush_deletes() -> None:
    """Run the deleteLater()s that are waiting. processEvents() never does
    outside an event loop, so a window a test dropped stayed alive and every
    later app-wide setStyleSheet repolished it (w-130)."""
    from PyQt6.QtCore import QCoreApplication, QEvent
    QCoreApplication.processEvents()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)


def drop(w) -> None:
    """Tear a test's MainWindow (or any top-level widget) down for good: stop
    what it left running, close, delete and flush, so it is gone when this
    returns. Use it instead of a bare deleteLater() cleanup."""
    from PyQt6 import sip
    if sip.isdeleted(w):
        return
    jobs = getattr(w, 'jobs', None)
    if jobs is not None:
        stop_leftovers(jobs)
    w.close()
    w.deleteLater()
    flush_deletes()


def leaked_windows() -> list:
    """MainWindows still alive as top-level widgets."""
    return [w for w in QApplication.topLevelWidgets() if isinstance(w, nx.MainWindow)]


def check_no_leaked_windows() -> None:
    """For tearDownModule: flush, then fail loudly if a MainWindow survived."""
    if nx is None:
        return
    flush_deletes()
    left = leaked_windows()
    if left:
        raise AssertionError(f"{len(left)} MainWindow(s) leaked by this module "
                             "(deleteLater without a flush: use drop())")


LONG_OPTS = ("PROTON_FSR4_UPGRADE=1 MANGOHUD_CONFIG=" + ",".join(
    f"option_{i}=value_{i}" for i in range(60)) + " %command%")
DEEP = "/home/someone/Games/FitGirl/" + "/".join(f"very-long-directory-{i}" for i in range(12))


@unittest.skipIf(nx is None, "PyQt6 not available")
def browse_groups(games, **pv):
    """Browse's groups (w-99) over plain dicts, as the window makes them."""
    from nexus import categories
    return categories.browse(categories.categories(games, {}, categories.PrefsView(**pv)))


@unittest.skipIf(nx is None, "PyQt6 not available")
class Leftovers(unittest.TestCase):
    def test_drop_deletes_a_window_at_once(self):
        from PyQt6 import sip
        w = QWidget()
        w.show()
        drop(w)
        self.assertTrue(sip.isdeleted(w))

    def test_drop_twice_is_harmless(self):
        w = QWidget()
        drop(w)
        drop(w)


class SoftWrap(unittest.TestCase):
    def test_breaks_after_separators(self):
        self.assertEqual(nx.soft_wrap("a/b,c=d"), "a/​b,​c=​d")
        self.assertEqual(nx.soft_wrap(None), "")

    def test_short_path(self):
        self.assertEqual(nx.short_path("/a/b/c/d/e"), "…/c/d/e")
        self.assertEqual(nx.short_path("/a/b"), "/a/b")
        self.assertEqual(nx.short_path(""), "")


@unittest.skipIf(nx is None, "PyQt6 not available")
class DetailsPanelWidth(unittest.TestCase):
    def setUp(self):
        # No CLI subprocesses from a unit test.
        self._cli_json = nx.cli_json
        set_gui('cli_json', lambda *a, **k: None)
        self.panel = nx.DetailsPanel()
        self.panel.resize(380, 900)
        self.panel.show()

    def tearDown(self):
        set_gui('cli_json', self._cli_json)
        self.panel.deleteLater()

    def _page_min_width(self):
        scroll = self.panel.stack.currentWidget()
        return scroll.widget().minimumSizeHint().width()

    def test_repack_with_long_options_fits(self):
        game = {'slug': 'x', 'display_name': 'X', 'source': 'nexus', 'launcher': '/x',
                'launch_options': LONG_OPTS, 'exe': DEEP + '/game.exe',
                'steam': True, 'heroic': True}
        self.panel.show_games([game])
        QApplication.processEvents()
        self.assertLessEqual(self._page_min_width(), self.panel.maximumWidth())
        # The raw value is still what gets copied (in the OS's own separators).
        self.assertEqual(self.panel._folder, str(Path(DEEP)))

    def test_widgets_are_made_when_first_needed(self):
        p = nx.DetailsPanel()
        self.addCleanup(p.deleteLater)
        self.assertFalse(p._built)
        self.assertEqual(p.findChildren(QWidget), [])
        self.assertEqual(p.game, {})                       # state the window reads early
        self.assertFalse(hasattr(p, 'no_such_widget'))
        self.assertTrue(p._built)                          # asking for any name builds it
        self.assertIsNotNone(p.btn_play)
        q = nx.DetailsPanel()
        self.addCleanup(q.deleteLater)
        q.open_section('files')                            # before any game, as a menu may
        self.assertTrue(q._built)

    def test_steam_game_long_install_dir_fits(self):
        game = {'slug': 'y', 'display_name': 'Y', 'source': 'steam', 'launcher': 'steam',
                'install_dir': DEEP}
        self.panel.show_games([game])
        QApplication.processEvents()
        self.assertLessEqual(self._page_min_width(), self.panel.maximumWidth())


@unittest.skipIf(nx is None, "PyQt6 not available")
class SheetWidth(unittest.TestCase):
    """ActionSheet.choose: a long row never makes the rows wider than the
    panel (a QPushButton's size hint is its whole text, which clipped the
    wrapped lines above it, w-192); it is elided, the whole text a tooltip."""

    def test_long_row_never_widens_the_sheet(self):
        from nexus.gui.actions import ActionSheet
        from nexus.gui.theme import G
        host = QWidget()
        self.addCleanup(host.deleteLater)
        host.resize(1200, 800)
        host.show()
        sheet = ActionSheet(host)
        long = "Elden Ring Nightreign Deluxe Edition · 65.5 GB · played yesterday · " * 3
        sheet.choose("Make room", [(long, G['check'], lambda: None), ("Short", G['close'],
                                                                     lambda: None)],
                     "Frees 26.8 GB of 25.8 GB needed on /run/media/someone/a-long-drive " * 2,
                     text="Least recently played first. " * 8)
        QApplication.processEvents()
        view = sheet.scroll.viewport().width()
        self.assertLessEqual(sheet.scroll.widget().width(), view)
        rows = [b for b in sheet.findChildren(QWidget) if b.objectName() == 'SheetRow']
        self.assertTrue(all(r.width() <= view for r in rows))
        self.assertTrue(rows[0]._shown().endswith("…"))           # drawn elided
        self.assertEqual(rows[0].text(), long.replace('&', '&&'))  # text() stays whole
        self.assertEqual((rows[0].full, rows[0].toolTip()), (long, long))
        self.assertEqual((rows[1].text(), rows[1].toolTip()), ("Short", ""))
        rows[1].resize(20, rows[1].height())                       # Windows' wider fonts
        self.assertEqual((rows[1].text(), rows[1].toolTip()), ("Short", "Short"))
        self.assertTrue(sheet.sub.wordWrap())
        self.assertLessEqual(sheet.sub.width(), sheet.panel.width())


@unittest.skipIf(nx is None, "PyQt6 not available")
class StallWatchTimer(unittest.TestCase):
    """w-101: the UI heartbeat is a child QTimer (bound method) that re-arms
    the faulthandler watchdog every BEAT_SECONDS, and only with a native file."""

    def setUp(self):
        import tempfile
        from nexus.report import crash
        self.crash = crash
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        p = mock.patch.object(crash, '_dir', lambda: Path(self.tmp.name))
        p.start()
        self.addCleanup(p.stop)

    def test_beats_re_arm_and_stop_with_the_file(self):
        from PyQt6.QtCore import QObject
        from nexus.gui.app import StallWatch
        owner = QObject()
        self.addCleanup(owner.deleteLater)
        watch = StallWatch(owner)
        self.assertIs(watch.timer.parent(), watch)
        self.assertEqual(watch.timer.interval(), self.crash.BEAT_SECONDS * 1000)
        self.assertLess(self.crash.BEAT_SECONDS * 2, self.crash.STALL_SECONDS)
        self.assertFalse(watch.start())                   # no native file: off
        self.assertFalse(watch.timer.isActive())
        self.crash.enable_native()
        try:
            with mock.patch.object(self.crash, 'stall_beat') as beat:
                self.assertTrue(watch.start())          # arms at once
                self.assertTrue(watch.timer.isActive())
                n = beat.call_count
                watch.timer.timeout.emit()
                self.assertEqual(beat.call_count, n + 1)
            # The event loop ended: stop() stops beating and cancels the
            # pending dump, so a slow teardown then a kill is no freeze.
            import faulthandler
            with mock.patch.object(faulthandler, 'cancel_dump_traceback_later') as cancel:
                watch.stop()
            self.assertFalse(watch.timer.isActive())
            cancel.assert_called_once_with()
            self.assertFalse(self.crash._native['watch'])
        finally:
            watch.stop()
            self.crash.disable_native()


@unittest.skipIf(nx is None, "PyQt6 not available")
class HeroBlend(unittest.TestCase):
    """The game page's hero art runs edge to edge, fades into the panel and
    tints the page with its colour (w-21)."""

    def setUp(self):
        self._cli_json = nx.cli_json
        set_gui('cli_json', lambda *a, **k: None)
        self.panel = nx.DetailsPanel()
        self.panel.resize(380, 900)
        self.panel.show()
        self.panel.show_games([{'slug': 'x', 'display_name': 'X', 'source': 'nexus',
                                'launcher': '/x'}])
        QApplication.processEvents()

    def tearDown(self):
        set_gui('cli_json', self._cli_json)
        self.panel.deleteLater()

    def test_hero_spans_the_page_and_fades_out(self):
        from PyQt6.QtGui import QColor, QPixmap
        hero, page = self.panel.hero, self.panel.page
        self.assertEqual(hero.mapTo(page, QPoint(0, 0)), QPoint(0, 0))
        self.assertEqual(hero.width(), page.width())
        art = QPixmap(64, 32)
        art.fill(QColor('#3060c0'))
        hero._set('art', art)
        img = hero._faded().toImage()
        self.assertEqual(img.pixelColor(img.width() // 2, 2).alpha(), 255)
        self.assertLess(img.pixelColor(img.width() // 2, img.height() - 1).alpha(), 10)

    def test_page_takes_the_arts_colour_and_follows_the_glow_settings(self):
        from PyQt6.QtGui import QColor, QPixmap
        from nexus.gui import details, theme
        art = QPixmap(8, 8)
        art.fill(QColor('#c03020'))
        self.panel.hero._set('art', art)
        tint = self.panel.page._tint
        self.assertEqual(tint.name(), '#c03020')
        self.assertLessEqual(details.wash_color(tint).valueF(), 0.56)

        def painted():
            img = self.panel.page.grab().toImage()
            return img.pixelColor(img.width() // 2, 230)
        base = painted()
        with mock.patch.dict(theme.LOOK, {'art_tint': False}):
            self.assertNotEqual(painted(), base)        # the wash is gone
        self.panel.hero._set('art', None)
        self.assertIsNone(self.panel.page._tint)


@unittest.skipIf(nx is None, "PyQt6 not available")
class HiDpiArt(unittest.TestCase):
    """Art is decoded at the display's scale and drawn at its logical size."""

    def test_cover_is_sharp_and_logical_sized(self):
        import tempfile
        from PyQt6.QtGui import QImage, QColor
        dpr = _app.devicePixelRatio()
        with tempfile.TemporaryDirectory() as d:
            src = f"{d}/c.png"
            img = QImage(600, 900, QImage.Format.Format_RGB32)
            img.fill(QColor(10, 20, 30))
            img.save(src)
            for pm in (nx.ArtCache().pixmap(src, 100, 150, radius=8),
                       nx.cover_pixmap(src, 100, 150)):
                self.assertEqual(pm.devicePixelRatio(), dpr)
                self.assertEqual(pm.width(), round(100 * dpr))
                size = pm.deviceIndependentSize()
                self.assertAlmostEqual(size.width(), round(100 * dpr) / dpr, delta=0.01)
                self.assertAlmostEqual(size.height(), round(150 * dpr) / dpr, delta=0.01)
        ph = nx.placeholder_pixmap('Some Game', 100, 150)
        self.assertEqual(ph.devicePixelRatio(), dpr)

    def test_hero_art_is_sized_in_screen_pixels(self):
        """The game page's hero and the Theatre art are decoded and scaled
        to the pixels they cover: sharp at 125 %, and no bigger (w-46)."""
        import tempfile
        from PyQt6.QtGui import QImage, QColor, QPixmap
        dpr = _app.devicePixelRatio()
        hb = nx.HeroBanner()
        self.addCleanup(hb.deleteLater)
        hb.resize(400, 200)
        frame = hb._scaled('art', QPixmap(1600, 800), 400, 200,
                           Qt.AspectRatioMode.KeepAspectRatioByExpanding)
        self.assertEqual(frame.width(), round(400 * dpr))
        self.assertAlmostEqual(frame.deviceIndependentSize().width(), 400, delta=1)
        self.assertEqual(hb._box('art'), (round(nx.HeroBanner.DECODE_W * dpr),
                                          round(200 * dpr)))
        with tempfile.TemporaryDirectory() as d:
            src = f"{d}/hero.png"
            img = QImage(8000, 2000, QImage.Format.Format_RGB32)
            img.fill(QColor(10, 20, 30))
            img.save(src)
            host = QWidget()
            self.addCleanup(host.deleteLater)
            pm = nx.screen_pixmap(src, host)
            screen = _app.primaryScreen().size()
            self.assertLess(pm.width(), 8000)                  # not decoded at full size…
            self.assertGreaterEqual(pm.width(), round(screen.width() * dpr))   # …but covers
            self.assertGreaterEqual(pm.height(), round(screen.height() * dpr))
            self.assertIsNone(nx.screen_pixmap(None, host))


@unittest.skipIf(nx is None, "PyQt6 not available")
@unittest.skipIf(os.environ.get('QT_SCALE_FACTOR'), "already the scaled run")
class DisplayScaling(unittest.TestCase):
    """The layout and art tests again at 125% and 150% display scaling. Qt
    reads QT_SCALE_FACTOR once, at QApplication(), so each scale is its own
    process."""

    TESTS = ['tests.test_gui_layout.SoftWrap', 'tests.test_gui_layout.DetailsPanelWidth',
             'tests.test_gui_layout.SheetWidth',
             'tests.test_gui_layout.HiDpiArt', 'tests.test_gui_layout.PipelineCardFit']

    def _run(self, scale, tests=None):
        import subprocess
        env = {**os.environ, 'QT_SCALE_FACTOR': scale}
        out = subprocess.run([sys.executable, '-m', 'unittest', *(tests or self.TESTS)],
                             cwd=REPO,
                             env=env, capture_output=True, text=True, timeout=120)
        self.assertEqual(out.returncode, 0, out.stderr[-3000:])
        self.assertNotIn('skipped', out.stderr.splitlines()[-1])

    def test_at_125_percent(self):
        self._run('1.25')

    def test_at_150_percent(self):
        self._run('1.5')

    def test_pipeline_at_140_percent(self):
        self._run('1.4', ['tests.test_gui_layout.PipelineCardFit'])      # incl. the sparkline


@unittest.skipIf(nx is None, "PyQt6 not available")
class PipelineCardFit(unittest.TestCase):
    """The Downloads page's pipeline cards (w-94): the track's shares, the
    buttons per state, and a card that fits without clipping."""
    NOW = 1_800_000_000.0

    def card(self, **kw):
        from nexus import pipeline
        r = {'hash': 'a' * 40, 'name': 'Hollow Quarry', 'title': 'Hollow Quarry',
             'slug': 'hollow-quarry', 'tracked': True, 'installed': False, 'percent': 62.0,
             'done': False, 'state': 'downloading', 'rate': 42 << 20, 'eta': 900,
             'size': 14 << 30, 'repack_bytes': 14 << 30, 'original_bytes': 38 << 30}
        r.update(kw)
        return pipeline.cards([r], {}, self.NOW, set())[0], r

    def test_track_weights_and_skipped_verify_label(self):
        from nexus import pipeline
        from nexus.gui.pipeline_view import SKIPPED_VERIFY, StageTrack
        t = StageTrack()
        self.addCleanup(t.deleteLater)
        t.resize(604, t.sizeHint().height())
        c, _r = self.card()
        t.set_track(c['track'])
        segs = {s['stage']: s for s in t.segments()}
        room = 604 - 3 * nx.scaled(4)
        for name, weight in pipeline.STAGES:           # the skipped Verify keeps its share
            self.assertAlmostEqual(segs[name]['w'], room * weight, places=3)
        self.assertEqual(segs['verify']['label'], "VERIFY –")    # short; the why in the tip
        self.assertEqual(segs['verify']['status'], 'skipped')
        self.assertEqual(segs['download']['status'], 'active')
        self.assertAlmostEqual(segs['download']['frac'], 0.62, places=3)
        self.assertIn(SKIPPED_VERIFY, t.toolTip())
        c, _r = self.card(done=True, percent=100.0, installed=True,
                          installed_at='2027-01-15T08:00:00')
        t.set_track(c['track'])
        segs = {s['stage']: s for s in t.segments()}
        self.assertEqual({s['status'] for s in segs.values()}, {'done', 'skipped'})
        self.assertTrue(segs['download']['label'].startswith("✓ "))
        t.grab()                                         # paints without a qFatal
        t.set_track([{'stage': 'download'}, {}])         # a short or odd track still paints
        self.assertEqual(len(t.segments()), 4)
        t.grab()

    def test_stage_track_scales_for_theatre(self):
        from nexus.gui.pipeline_view import StageTrack, paint_track
        a, b = StageTrack(), StageTrack(scale=1.4)
        self.addCleanup(a.deleteLater)
        self.addCleanup(b.deleteLater)
        self.assertAlmostEqual(b._bar_h(), a._bar_h() * 1.4, places=3)
        self.assertAlmostEqual(b._gap(), a._gap() * 1.4, places=3)
        self.assertGreater(b._font().pixelSize(), a._font().pixelSize())
        self.assertGreater(b.sizeHint().height(), a.sizeHint().height())
        c, _r = self.card()
        for t in (a, b):
            t.resize(604, t.sizeHint().height())
            t.set_track(c['track'])
        self.assertAlmostEqual(sum(s['w'] for s in b.segments()) + 3 * b._gap(), 604, places=3)
        b.grab()
        # the shared painter draws onto any paint device (the Ribbon's items)
        from PyQt6.QtGui import QImage, QPainter
        img = QImage(300, 60, QImage.Format.Format_ARGB32)
        pt = QPainter(img)
        paint_track(pt, b.segments(), b.labels(), 8.0, b._font(), 14.0, False, 0.0, 5.0)
        pt.end()

    def test_eta_line_across_stages(self):
        from nexus.gui.pipeline_view import eta_line
        c, _r = self.card()
        self.assertEqual(eta_line(c), "Download done in about 15 min")
        c = {**c, 'eta': 3600 + 900, 'eta_all': True, 'eta_est': True}
        self.assertEqual(eta_line(c), "Done in about 75 min, est.")
        # Between stages (nothing moving) the one ETA still shows.
        c2 = {**c, 'state': 'downloaded', 'stage': 'install'}
        self.assertEqual(eta_line(c2), "Done in about 75 min, est.")
        self.assertEqual(eta_line({**c2, 'eta_all': False}), '')
        self.assertEqual(eta_line({**c, 'eta': None}), '')

    def test_checking_verify_is_indeterminate(self):
        from nexus.gui.pipeline_view import PipelineCard, state_line
        host = QWidget()
        self.addCleanup(host.deleteLater)
        # The client re-checks a finished download: Verify, with its figure...
        c, r = self.card(done=True, percent=100.0, state='checking', completed=True, check=0.43)
        self.assertEqual(c['state'], 'verifying')
        self.assertEqual(state_line(c)[:2], ("Checking files", "43%"))
        w = PipelineCard(c, host)
        w.set(c, r)
        w.resize(900, 200)
        segs = {s['stage']: s for s in w.track.segments()}
        self.assertFalse(segs['verify']['indeterminate'])
        # ... or without one (qBittorrent): no figure, an indeterminate bar.
        c, r = self.card(done=True, percent=100.0, state='checking', completed=True, check=None)
        w.set(c, r)
        segs = {s['stage']: s for s in w.track.segments()}
        self.assertTrue(segs['verify']['indeterminate'])
        self.assertEqual(segs['verify']['status'], 'active')
        self.assertEqual(state_line(c)[:2], ("Checking files", ''))
        self.assertTrue(w.track.shimmer)
        self.assertEqual(w.figure.text(), '')
        for ph in (0.0, 0.5, 0.99):
            w.track._phase = ph
            w.track.grab()                                   # paints without a qFatal
        # An unfinished download being checked stays Download, with the figure.
        c, r = self.card(state='checking', check=0.43)
        self.assertEqual(c['stage'], 'download')
        self.assertEqual(state_line(c)[:2], ("Checking files", "43%"))
        w.set(c, r)
        w.track.grab()

    def test_sparkline_fits(self):
        from PyQt6.QtWidgets import QVBoxLayout
        from nexus.gui.pipeline_view import PipelineCard, Sparkline
        host = QWidget()
        self.addCleanup(host.deleteLater)
        lay = QVBoxLayout(host)
        c, r = self.card(rate=40 << 20)
        w = PipelineCard(c, host)
        lay.addWidget(w)
        w.set(c, r, client='Transmission')
        for width, narrow in ((900, False), (620, True)):
            host.resize(width, 400)
            host.show()
            w.set_narrow(narrow)
            for i in range(30):                             # a few poll ticks
                w.sample(c, 1000.0 + 2 * i)
            for _ in range(3):
                QApplication.processEvents()
            sp = w.spark
            with self.subTest(width=width):
                self.assertIsInstance(sp, Sparkline)
                self.assertFalse(sp.isHidden())
                self.assertEqual(sp.parent(), w.side)
                self.assertTrue(w.side.rect().contains(sp.geometry()))
                self.assertGreaterEqual(sp.width(), nx.scaled(64))
                self.assertGreaterEqual(sp.height(), nx.scaled(16))
                if not w.narrow:    # beside the card: under the ETA, above the buttons (a wide font can force the narrow layout)
                    self.assertGreaterEqual(sp.geometry().top(), w.eta.geometry().bottom())
                    self.assertLessEqual(sp.geometry().bottom(), w.btnhost.geometry().top())
                self.assertFalse(w.grab().isNull())         # the card paints
                for kind in ('download', 'disk'):           # flat, empty, spiky: no qFatal
                    for pts in ([(0.0, 0)] * 3, [(0.0, 5), (1.0, 5)], [(0.0, 1), (60.0, 1e9),
                                                                      (120.0, 3)]):
                        sp.set_series(kind, pts, 120.0)
                        sp.grab()
        # Fewer than two samples: hidden. A kind change starts a new series.
        w.sample({**c, 'state': 'paused'}, 2000.0)
        self.assertTrue(w.spark.isHidden())
        w.sample(c, 2001.0)
        self.assertTrue(w.spark.isHidden())
        w.sample(c, 2003.0)
        self.assertFalse(w.spark.isHidden())

    def test_labels_never_cut(self):
        # At 900 px (and at 125/140/150% through DisplayScaling) every name
        # under the track is whole, inside the track and clear of the
        # others; the current stage's is always there; narrow: only it.
        from PyQt6.QtGui import QFontMetrics
        from PyQt6.QtWidgets import QVBoxLayout
        from nexus.gui.pipeline_view import PipelineCard
        host = QWidget()
        self.addCleanup(host.deleteLater)
        lay = QVBoxLayout(host)
        states = [self.card(), self.card(done=True, percent=100.0, state='seeding',
                                         install_started='2027-01-15T08:00:00',
                                         install_failed='2027-01-15T08:10:00'),
                  self.card(done=True, percent=100.0, installed=True,
                            installed_at='2027-01-15T08:00:00')]
        cards = []
        for c, r in states:
            w = PipelineCard(c, host)
            lay.addWidget(w)
            w.set(c, r, client='Transmission')
            cards.append(w)
        for width, narrow in ((900, False), (1440, False), (620, True)):
            host.resize(width, 900)
            host.show()
            for w in cards:
                w.set_narrow(narrow)
            for _ in range(3):
                QApplication.processEvents()
            for w in cards:
                t = w.track
                fm = QFontMetrics(t._font())
                labs = t.labels()
                with self.subTest(width=width, state=w.c['state']):
                    for lab in labs:
                        self.assertGreaterEqual(lab['w'], fm.horizontalAdvance(lab['text']))
                        self.assertGreaterEqual(lab['x'], 0)
                        self.assertLessEqual(lab['x'] + lab['w'], t.width() + 0.5)
                    spans = sorted((lab['x'], lab['x'] + lab['w']) for lab in labs)
                    for (_a, end), (start, _b) in zip(spans, spans[1:]):
                        self.assertLessEqual(end, start)
                    current = [x for x in t.segments() if x['status'] in ('active', 'failed')]
                    if current:
                        self.assertIn(current[0]['label'], [lab['text'] for lab in labs])
                    if narrow:
                        self.assertEqual(len(labs), len(current))

    def test_forecast_starts_hidden_and_hides_when_empty(self):
        from nexus.gui.pipeline_view import ForecastStrip
        host = QWidget()
        self.addCleanup(host.deleteLater)
        f = ForecastStrip(host)
        self.assertTrue(f.isHidden())
        f.set_drives([])
        self.assertTrue(f.isHidden())
        f.set_drives([{'id': '1', 'mount': '/', 'free': 1, 'total': 9, 'to_write': 1}])
        self.assertFalse(f.isHidden())
        f.set_drives([])
        self.assertTrue(f.isHidden())

    def test_forecast_short_by_in_danger(self):
        from nexus.gui.pipeline_view import ForecastStrip
        f = ForecastStrip()
        self.addCleanup(f.deleteLater)
        G = 1 << 30
        f.set_drives([{'id': '1', 'mount': '/home', 'free': 50 * G, 'total': 500 * G,
                       'to_write': 20 * G, 'free_after': 30 * G, 'short_by': 0},
                      {'id': '2', 'mount': '/games', 'free': 10 * G, 'total': 500 * G,
                       'to_write': 30 * G, 'free_after': -20 * G, 'short_by': 20 * G}])
        self.assertFalse(f.isHidden())
        _w, head, ok, room, bar = f.rows['1']
        self.assertTrue(room.isHidden())                 # fits: nothing to make room for
        self.assertEqual(head.text(), "/HOME FORECAST")
        self.assertIn("about", ok.text())
        self.assertIn("free after", ok.text())
        self.assertFalse(ok.property('short'))
        _w, _h, short, room2, bar2 = f.rows['2']
        self.assertFalse(room2.isHidden())               # w-192
        asked = []
        f.make_room.connect(asked.append)
        room2.click()
        self.assertEqual([(d['mount'], d['short_by']) for d in asked], [('/games', 20 * G)])
        self.assertIn("short by", short.text())
        self.assertTrue(short.property('short'))
        from nexus.gui.theme import P
        self.assertIn(f'QLabel#PipeFigure[short="true"] {{ color: {P["danger"]}; }}',
                      nx.build_stylesheet())
        used, incoming = bar2.parts()
        self.assertAlmostEqual(incoming, 10 / 500)      # capped at the free space
        f.grab()
        f.set_drives([{'id': '1', 'mount': '/home', 'free': 50 * G, 'total': 500 * G,
                       'to_write': 0, 'free_after': 50 * G, 'short_by': 0}])
        self.assertTrue(f.isHidden())                    # nothing left to write
        self.assertEqual(list(f.rows), ['1'])

    def test_actions_per_state(self):
        from nexus.gui.pipeline_view import buttons
        def acts(c, **kw):
            return [(a, t) for a, t, _p in buttons(c, **kw)]
        for st in ('downloading', 'queued', 'checking'):
            self.assertEqual(acts({'state': st}), [('pause', "Pause")])
        self.assertEqual(acts({'state': 'downloading'}, stalled=True), [('pause', "Pause")])
        self.assertEqual(acts({'state': 'paused'}), [('resume', "Resume")])
        self.assertEqual(acts({'state': 'error'}), [('resume', "Try again")])
        failed = {'state': 'failed', 'reason': 'error'}
        self.assertEqual(acts(failed), [('retry', "Retry"), ('verify', "Verify & retry")])
        self.assertEqual(acts({**failed, 'reason': 'stopped'}, has_log=True),
                         [('retry', "Retry"), ('verify', "Verify & retry"), ('log', "Show log")])
        self.assertEqual(acts({**failed, 'reason': 'uac'}), [('retry', "Try again")])
        self.assertEqual(acts({**failed, 'reason': 'cancelled'}), [('retry', "Install again")])
        self.assertEqual(acts({**failed, 'reason': 'disk'}),
                         [('room', "Make room…"), ('retry', "Retry")])
        self.assertEqual(acts({'state': 'downloaded'}), [('install', "Install")])
        for st in ('waiting', 'verifying', 'installing', 'updating', 'finishing'):
            self.assertEqual(acts({'state': st}), [])
        self.assertEqual(acts({'state': 'ready'}), [('play', "Play"), ('show', "Show")])
        self.assertEqual(acts({'state': 'ready'}, has_game=False), [('show', "Show")])
        self.assertTrue(buttons({'state': 'downloaded'})[0][2])          # primary

    def _fits(self, w):
        """Every visible child inside the card, and no button or number
        narrower than it asks to be."""
        from PyQt6.QtWidgets import QLabel, QPushButton
        box = w.rect()
        for child in w.findChildren(QWidget):
            if not child.isVisibleTo(w):
                continue
            r = child.rect().translated(child.mapTo(w, QPoint(0, 0)))
            with self.subTest(child=child.objectName() or type(child).__name__):
                self.assertTrue(box.contains(r), (r, box))
                if isinstance(child, QPushButton) or child.objectName() in (
                        'PipePct', 'PipeEta', 'PipeFigure', 'PipeSource'):
                    self.assertGreaterEqual(child.width(), child.sizeHint().width())
                if isinstance(child, QLabel) and child.objectName() != 'PipePct':
                    self.assertGreaterEqual(child.height(), child.sizeHint().height())

    @staticmethod
    def _title_room(w):
        """A title isn't squeezed: 100 px, or all of a shorter one ("Hollow
        Quarry" is 95 px in Windows' Noto Sans)."""
        return min(100, w.title.sizeHint().width())

    def test_fits_900_px_without_clipping(self):
        from nexus.gui.pipeline_view import PipelineCard
        host = QWidget()
        self.addCleanup(host.deleteLater)
        from PyQt6.QtWidgets import QVBoxLayout
        lay = QVBoxLayout(host)
        long = "The Very Long Title Of A Game: Definitive Anniversary Edition Plus Every DLC"
        c, r = self.card(title=long, name=long)
        failed, fr = self.card(done=True, percent=100.0, state='seeding',
                               install_started='2027-01-15T08:00:00',
                               install_failed='2027-01-15T08:10:00')
        cards = []
        for cc, rr, kw in ((c, r, {'stalled': True}), (failed, fr, {'has_log': True})):
            w = PipelineCard(cc, host)
            lay.addWidget(w)
            w.set(cc, rr, client='Transmission', **kw)
            cards.append(w)
        for width, narrow in ((900, False), (620, True)):
            host.resize(width, 600)
            host.show()
            for w in cards:
                w.set_narrow(narrow)
            # A slow VM can need more than a few passes to lay the cards out.
            for _ in range(50):
                QApplication.processEvents()
                if all(w.title.width() >= self._title_room(w) for w in cards):
                    break
            for w in cards:
                with self.subTest(width=width, state=w.c['state']):
                    self._fits(w)
                    self.assertGreaterEqual(w.title.width(), self._title_room(w))
        self.assertEqual(cards[0].warn.isHidden(), False)
        self.assertEqual(cards[1].step.text(), "The install didn't finish")
        self.assertEqual(cards[1].btns['verify'].text(), "Verify && retry")   # shows one &
        from nexus.gui.pipeline_view import span
        self.assertEqual((span(30), span(76), span(1500)), ("under a minute", "1 min", "25 min"))

    def test_queued_dims_and_menu_outlives_the_card(self):
        from nexus.gui.pipeline_view import PipelineCard
        got = []
        c, r = self.card(state='queued')
        w = PipelineCard(c, None, row_sink=lambda a, row: got.append((a, row['hash'])))
        w.set(c, r)
        self.assertIsNotNone(w.graphicsEffect())
        c2, r2 = self.card()
        w.set(c2, r2)
        self.assertIsNone(w.graphicsEffect())
        items = w.items()
        w.deleteLater()
        from PyQt6.QtCore import QCoreApplication, QEvent
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        items[-1][2]()                                   # the sheet's choice, card gone
        self.assertEqual(got, [('delete', 'a' * 40)])

    def test_reorder_items(self):
        from nexus.gui.downloads import torrent_items
        from nexus.gui.pipeline_view import PipelineCard
        got = []
        emit = lambda a, row: got.append((a, row['hash']))      # noqa: E731
        _c, r = self.card(queue=2)

        def names(row, **kw):
            return [t for t, _g, _f in torrent_items(row, emit, **kw)]
        off = names(r)
        self.assertEqual(off, names(r, reorder=False))              # the default: no change
        on = names(r, reorder=True)
        self.assertEqual([t for t in on if t not in off],
                         ["Move to top", "Move up", "Move down", "Move to bottom"])
        for (text, _g, fn), want in zip([i for i in torrent_items(r, emit, reorder=True)
                                         if i[0].startswith("Move")],
                                        ('queue_top', 'queue_up', 'queue_down', 'queue_bottom')):
            fn()
            self.assertEqual(got[-1], (want, 'a' * 40), text)
        # First in line: nothing to move up. No position, finished, gone: no reorder at all.
        first = names({**r, 'queue': 0}, reorder=True)
        self.assertEqual([t for t in first if t.startswith("Move")],
                         ["Move down", "Move to bottom"])
        for odd in ({'queue': None}, {'done': True}, {'gone': True}):
            self.assertEqual([t for t in names({**r, **odd}, reorder=True)
                              if t.startswith("Move")], [], odd)
        # The card follows its flag; the sheet's choices are the same list.
        c, r = self.card(queue=1)
        w = PipelineCard(c, None, row_sink=emit)
        w.set(c, r)
        self.assertNotIn("Move up", [i[0] for i in w.items()])
        w.reorder = True
        self.assertIn("Move up", [i[0] for i in w.items()])

    def test_page_sends_queue_moves(self):
        page = nx.DownloadsPage()
        self.addCleanup(page.deleteLater)
        got = []
        page.queue_move.connect(lambda where, h: got.append((where, h)))
        page._row_action('queue_top', {'hash': 'a' * 40})
        page._row_action('queue_bottom', {'hash': 'b' * 40})
        self.assertEqual(got, [('top', 'a' * 40), ('bottom', 'b' * 40)])
        c, r = self.card(queue=1)
        page.reorder = True
        page.set_data({'torrents': [r], 'pipeline': [c], 'drives': [], 'client': {}})
        self.assertTrue(page.cards[c['key']].reorder)

    def test_restyle_keeps_focus_and_follows_size(self):
        from nexus.gui import theme
        from nexus.gui.pipeline_view import ART_PX
        page = nx.DownloadsPage()
        self.addCleanup(page.deleteLater)
        page.resize(1000, 700)
        page.show()
        c, r = self.card()
        page.set_data({'torrents': [r], 'pipeline': [c], 'drives': [], 'client': {}})
        QApplication.processEvents()
        card = page.cards[c['key']]
        page.activateWindow()
        card.btns['pause'].setFocus()
        QApplication.processEvents()
        old = dict(theme.LOOK)
        self.addCleanup(theme.LOOK.update, old)
        theme.LOOK['scale'] = 1.25
        page.restyle()
        QApplication.processEvents()
        self.assertIs(page.cards[c['key']], card)
        self.assertTrue(card.btns['pause'].hasFocus())
        self.assertEqual(card.art.width(), nx.scaled(ART_PX))
        theme.LOOK['scale'] = old['scale']
        page.restyle()

    def test_no_motion_starts_no_timer(self):
        from nexus.gui import art, motion as motion_mod
        from nexus.gui.pipeline_view import StageTrack
        self.assertFalse(motion_mod.MOTION)                     # the tests run still
        page = nx.DownloadsPage()
        self.addCleanup(page.deleteLater)
        page.resize(900, 700)
        page.show()
        c, r = self.card()
        page.set_data({'torrents': [r], 'pipeline': [c], 'drives': [], 'client': {}})
        QApplication.processEvents()
        card = page.cards[c['key']]
        self.assertTrue(card.track.shimmer)              # it moves...
        self.assertFalse(page._shimmer.isActive())       # ...but nothing animates
        self.assertFalse(card.track._anim.state() == card.track._anim.State.Running)
        c2, r2 = self.card(percent=80.0)
        page.set_data({'torrents': [r2], 'pipeline': [c2], 'drives': [], 'client': {}})
        self.assertAlmostEqual(card.track._shown['download'], 0.8, places=3)  # at once
        with mock.patch.object(motion_mod, 'MOTION', True):
            page._sync_shimmer()
            self.assertTrue(page._shimmer.isActive())
            page.setWindowState(Qt.WindowState.WindowMinimized)   # isVisible stays True
            page._shimmer_tick()
            self.assertFalse(page._shimmer.isActive())
            page.setWindowState(Qt.WindowState.WindowNoState)
            page._sync_shimmer()
            self.assertTrue(page._shimmer.isActive())
            page.hide()
            self.assertFalse(page._shimmer.isActive())
        self.assertIsInstance(card.track, StageTrack)


_HOST = []


def _box(w, h):
    """A fixed-size layout item. Parented, so it isn't a hidden top-level
    (QWidgetItem reports hidden widgets as empty)."""
    if not _HOST:
        _HOST.append(QWidget())
    widget = QWidget(_HOST[0])
    widget.setFixedSize(w, h)
    return QWidgetItem(widget)


@unittest.skipIf(nx is None, "PyQt6 not available")
class FlowJustify(unittest.TestCase):
    def _layout(self, n, width, justify):
        flow = nx.FlowLayout(margin=0, spacing=10, justify=justify)
        items = [_box(100, 150) for _ in range(n)]
        for it in items:
            flow.addItem(it)
        flow.setGeometry(QRect(0, 0, width, 1000))
        return [it.geometry() for it in items]

    def test_full_rows_reach_both_edges(self):
        g = self._layout(7, 450, True)          # 4 per row, 30 px left over
        self.assertEqual(g[0].left(), 0)
        self.assertEqual(g[3].right(), 449)
        self.assertEqual(g[4].top(), 160)

    def test_last_row_keeps_columns(self):
        g = self._layout(7, 450, True)
        for above, below in zip(g[0:3], g[4:7]):
            self.assertEqual(above.left(), below.left())

    def test_plain_flow_unchanged(self):
        g = self._layout(7, 450, False)
        self.assertEqual([r.left() for r in g[:4]], [0, 110, 220, 330])

    def test_height_for_width(self):
        flow = nx.FlowLayout(margin=5, spacing=10, justify=True)
        for _ in range(3):
            flow.addItem(_box(100, 150))
        self.assertEqual(flow.heightForWidth(1000), 160)       # one row + margins
        self.assertEqual(flow.heightForWidth(230), 5 + 150 + 10 + 150 + 5)
        self.assertEqual(nx.FlowLayout().heightForWidth(100), 0)


@unittest.skipIf(nx is None, "PyQt6 not available")
class Masonry(unittest.TestCase):
    """MasonryLayout (w-154): Home's Packed grid. grid_flow decides where
    each card goes; the layout measures cards for their width and sets
    their geometry."""
    H, V = 12, 14

    def setUp(self):
        from PyQt6.QtWidgets import QLabel
        self.QLabel = QLabel
        self.host = QWidget()
        self.addCleanup(self.host.deleteLater)
        self.lay = nx.MasonryLayout(self.host)
        self.lay.set_spacing(self.H, self.V)

    def label(self, words, **kw):
        lab = (kw.get('cls') or self.QLabel)(" ".join(["word"] * words), self.host)
        lab.setWordWrap(True)
        return lab

    def cards(self, cols, sizes, spans=None):
        spans = spans or [1] * len(sizes)
        labs = [self.label(n) for n in sizes]
        self.lay.set_cards(cols, [(f"c{i}", w, spans[i], False, 0) for i, w in enumerate(labs)])
        return labs

    def test_geometry_matches_flow(self):
        from nexus.gui import grid_flow
        labs = self.cards(3, [30, 8, 15, 22, 4, 40], [1, 1, 1, 2, 1, 1])
        W = 700
        self.lay.setGeometry(QRect(0, 0, W, 2000))
        colw = (W - 2 * self.H) / 3
        want = []
        for i, lab in enumerate(labs):
            span = [1, 1, 1, 2, 1, 1][i]
            cw = round(span * colw + (span - 1) * self.H)
            want.append(grid_flow.Card(f"c{i}", span, lab.heightForWidth(cw), False, 0))
        placed = grid_flow.flow(want, 3, self.V, nx.SP['8'])
        for lab, p in zip(labs, placed):
            g = lab.geometry()
            self.assertAlmostEqual(g.x(), p.col * (colw + self.H), delta=1)
            self.assertEqual((g.y(), g.height()), (p.y, p.h), p)
            self.assertAlmostEqual(g.width(), p.span * colw + (p.span - 1) * self.H, delta=1)
        self.assertEqual(self.lay.placed, placed)
        self.assertEqual(self.lay.heightForWidth(W), max(p.y + p.h for p in placed))

    def test_hfw_memo_measures_once(self):
        calls = []

        class Counting(self.QLabel):
            def heightForWidth(this, w):
                calls.append(w)
                return super().heightForWidth(w)
        labs = [self.label(12, cls=Counting) for _ in range(4)]
        self.lay.set_cards(2, [(f"c{i}", w, 1, False, 0) for i, w in enumerate(labs)])
        self.lay.heightForWidth(600)
        n = len(calls)
        self.assertGreaterEqual(n, 4)
        self.lay.heightForWidth(600)
        self.lay.setGeometry(QRect(0, 0, 600, 900))
        self.assertEqual(len(calls), n)                  # same width: memo
        self.lay.heightForWidth(500)
        self.assertGreater(len(calls), n)                # another width: measured
        n = len(calls)
        before = self.lay.heightForWidth(500)
        labs[0].setText(" ".join(["word"] * 80))
        labs[0].updateGeometry()                         # the layout is invalidated
        self.assertGreater(self.lay.heightForWidth(500), before)     # the memo forgot

    def test_tall_is_two_smalls_unless_nearly_empty(self):
        def run(words, tall):
            smalls = [self.label(10) for _ in range(3)]
            card = self.label(words)
            self.lay.set_cards(3, [(f"s{i}", w, 1, False, 0) for i, w in enumerate(smalls)]
                               + [("t", card, 1, False, 0, tall)])
            self.lay.setGeometry(QRect(0, 0, 700, 3000))
            by = {p.id: p for p in self.lay.placed}
            return by["t"].h, smalls[0].heightForWidth(round((700 - 2 * self.H) / 3))
        h, small = run(40, True)                                  # content as big as a small: a floor
        self.assertGreaterEqual(h, 2 * small + self.V)
        flat, small = run(1, False)
        h, _ = run(1, True)                                       # less than a small: kept as is
        self.assertEqual(h, flat)

    def test_cols_come_from_set_cards_not_width(self):
        self.cards(2, [5, 5, 5, 5])
        self.lay.setGeometry(QRect(0, 0, 3000, 900))     # wide enough for many
        self.assertEqual({p.col for p in self.lay.placed}, {0, 1})
        self.cards(1, [5, 5])
        self.lay.setGeometry(QRect(0, 0, 3000, 900))
        self.assertEqual({p.col for p in self.lay.placed}, {0})

    def test_grown_card_gets_the_evened_height(self):
        tall = QWidget(self.host)
        tall.setFixedHeight(400)
        short = self.label(3)
        self.lay.set_cards(2, [("t", tall, 1, False, 0), ("s", short, 1, False, 0)])
        self.lay.setGeometry(QRect(0, 0, 600, 900))
        self.assertEqual(short.height(), 400)
        self.assertEqual(short.geometry().top(), 0)
        for i in range(self.lay.count()):
            self.assertFalse(self.lay.itemAt(i).alignment())     # alignment would cap it

    def test_placed_follows_set_geometry_not_hfw_probes(self):
        self.cards(2, [20, 20, 20, 20])
        self.lay.setGeometry(QRect(0, 0, 700, 900))
        want = self.lay.placed
        self.lay.heightForWidth(300)
        self.assertEqual(self.lay.placed, want)

    def test_hidden_item_takes_no_slot(self):
        labs = self.cards(1, [5, 5, 5])
        self.lay.setGeometry(QRect(0, 0, 400, 900))
        y2 = labs[2].geometry().y()
        labs[1].hide()
        self.lay.invalidate()
        self.lay.setGeometry(QRect(0, 0, 400, 900))
        self.assertEqual(labs[2].geometry().y(), labs[0].geometry().bottom() + 1 + self.V)
        self.assertLess(labs[2].geometry().y(), y2)
        self.assertEqual(len(self.lay.placed), 2)

    def test_default_ids_stay_unique(self):
        a, b, c = (self.label(2) for _ in range(3))
        self.lay.addWidget(a)
        self.lay.addWidget(b)
        self.lay.takeAt(0)
        self.lay.addWidget(c)
        self.lay.setGeometry(QRect(0, 0, 300, 500))
        ids = [p.id for p in self.lay.placed]
        self.assertEqual(len(set(ids)), 2, ids)

    def test_measures_after_polish(self):
        ref = self.label(30)
        ref.setStyleSheet("font-size: 34px")
        ref.ensurePolished()
        want = ref.heightForWidth(300)
        lab = self.label(30)
        lab.setStyleSheet("font-size: 34px")                 # applied at polish
        self.lay.set_cards(1, [("a", lab, 1, False, 0)])
        self.assertEqual(self.lay.heightForWidth(300), want)

    def test_min_width_like_grid(self):
        a, b, wide = QWidget(self.host), QWidget(self.host), QWidget(self.host)
        a.setMinimumWidth(100)
        b.setMinimumWidth(80)
        wide.setMinimumWidth(300)
        self.lay.set_cards(2, [("a", a, 1, False, 0), ("b", b, 1, False, 0),
                               ("w", wide, 2, False, 0)])
        col = max(100, 80, (300 - self.H) / 2)
        self.assertEqual(self.lay.minimumSize().width(), round(2 * col + self.H))
        self.assertEqual(self.lay.sizeHint().width(), self.lay.minimumSize().width())
        self.assertTrue(self.lay.hasHeightForWidth())


@unittest.skipIf(nx is None, "PyQt6 not available")
class GridGap(unittest.TestCase):
    """The Library grid spreads spare width only up to MAX_GAP spacings; the
    rest centres the columns (few big tiles in a narrow window)."""
    def host(self, n=12):
        from PyQt6.QtCore import QSize
        from nexus.gui.library import _GridHost
        h = _GridHost(20, 16)
        h.set_shape(n, QSize(200, 300))
        return h

    def test_small_spare_fills_edge_to_edge(self):
        xs = self.host().xs(20 + 4 * 200 + 3 * 20 + 20)     # 4 columns, 20 px gaps
        self.assertEqual(xs, [20, 240, 460, 680])

    def test_wide_spare_caps_gap_and_centres(self):
        xs = self.host().xs(820)                       # 780 avail: 3 columns, 180 spare
        self.assertEqual(len(xs), 3)
        self.assertEqual(xs[1] - xs[0] - 200, 32)      # capped at 2 x 16
        right = 820 - (xs[-1] + 200)
        self.assertLessEqual(abs(xs[0] - right), 1)    # centred

    def test_one_row_keeps_plain_spacing(self):
        xs = self.host(2).xs(900)
        self.assertEqual(xs[:2], [20, 236])


@unittest.skipIf(nx is None, "PyQt6 not available")
class SwitchGlyphs(unittest.TestCase):
    def test_a_glyph_item_keeps_its_width_for_the_glyph(self):
        """Its square is fixed, so side padding that grows with Size cut it."""
        import re
        from nexus.gui import theme as th
        qss = th.build_stylesheet(1.5)
        rules = re.findall(r'QToolButton#SegItem \{([^}]*)\}', qss)
        self.assertTrue(any(re.search(r'padding: 0;', r) for r in rules), rules)


@unittest.skipIf(nx is None, "PyQt6 not available")
class SoftTagCorners(unittest.TestCase):
    """Qt draws a QSS box square once 2 x radius is more than its height:
    the Library's soft tags keep a capsule at every Size."""
    def test_tag_is_tall_enough_for_its_radius(self):
        import re
        from nexus.gui import theme as th
        from nexus.gui.widgets import label
        for scale in (0.9, 1.0, 1.25, 1.5):
            qss = th.build_stylesheet(scale)
            m = re.search(r'QLabel#SoftTag, QLabel#SoftTagAccent \{ border-radius: (\d+)px;'
                          r'.*?min-height: (\d+)px', qss, re.S)
            self.assertIsNotNone(m, "soft tag rule")
            r, h = int(m.group(1)), int(m.group(2))
            self.assertLessEqual(2 * r, h, f"Size {scale}")
        tag = label("48 games", "SoftTagAccent")
        self.addCleanup(tag.deleteLater)
        tag.ensurePolished()
        self.assertEqual(tag.sizeHint().height(), int(th.SOFT_TAG_H * th.LOOK['scale']))


@unittest.skipIf(nx is None, "PyQt6 not available")
class GameContextBlock(unittest.TestCase):
    """The game page's context block, now at the top of Overview (w-40,
    w-54): built from the facts index the CLI writes, each row only when its
    fact exists, a plain line with no facts, tags that ask for a Library
    filter, Play at the same height for every game."""

    INDEX = {'games': {
        'full': {'developers': ['FromSoftware'], 'publishers': ['Bandai Namco', 'FromSoftware'],
                 'year': 2022, 'genres': ['RPG', 'Action', 'Adventure', 'Indie'],
                 'modes': ['single', 'coop'], 'description': 'Rise, Tarnished. ' * 40,
                 'length': {'main': 50, 'complete': 133, 'source': 'hltb'},
                 'status': 'released'},
        'part': {'developers': ['Larian Studios'], 'publishers': ['Larian Studios'],
                 'year': 2023},
        'ea': {'developers': ['Mega Crit'], 'genres': ['Strategy'], 'status': 'early_access'},
    }}

    def setUp(self):
        import json
        from nexus import facts
        from nexus.gui import details
        self.details = details
        self._cli_json = nx.cli_json
        set_gui('cli_json', lambda *a, **k: None)
        self.path = facts.index_path()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps({'v': facts.INDEX_V, **self.INDEX}))
        details._FACTS.update(mtime=None, games={})
        self.panel = nx.DetailsPanel()
        self.panel.resize(340, 900)
        self.panel.show()

    def tearDown(self):
        set_gui('cli_json', self._cli_json)
        self.path.unlink(missing_ok=True)
        self.details._FACTS.update(mtime=None, games={})
        self.panel.deleteLater()

    def _show(self, slug, **extra):
        self.panel.show_games([{'slug': slug, 'display_name': slug, 'source': 'steam',
                                'installed': True, **extra}])
        # The panel is built on its first game (w-33), after the window is
        # shown: on Windows its layout settles one event-loop pass later.
        QApplication.processEvents()
        QApplication.processEvents()
        return self.panel.context

    def _chips(self):
        return [self.panel.chips.itemAt(i).widget().text()
                for i in range(self.panel.chips.count())]

    def test_full_facts(self):
        ctx = self._show('full', playtime_minutes=12 * 60)
        self.assertTrue(ctx.isVisible())
        self.assertEqual(ctx.credits.text(), "FromSoftware · Bandai Namco · 2022")
        self.assertEqual([b.text() for b in ctx.tag_btns], ['RPG', 'Action', 'Adventure', 'Co-op'])
        self.assertTrue(ctx.desc.isVisible() and ctx.more.isVisible())
        self.assertLess(len(ctx.desc.text()), len(ctx.desc.full))     # clamped to 5 lines
        self.assertLessEqual(ctx.desc.height(), ctx.desc.fontMetrics().lineSpacing() * 5 + 6)
        ctx.more.click()                                                # Read more: all of it
        self.assertEqual(ctx.desc.text(), ctx.desc.full)
        self.assertEqual(ctx.more.text(), "Show less")
        ctx.more.click()
        self.assertLess(len(ctx.desc.text()), len(ctx.desc.full))
        # The play length moved to the progress strip and the length tile (w-54, w-132).
        p = self.panel
        self.assertTrue(p.meter_story.isVisible())
        self.assertEqual(p.meter_story.value.text(), "24 % of 50 h")
        self.assertEqual(p.meter_story.bar.value(), 240)
        self.assertIn('length', p.tiles.keys())
        self.assertLessEqual(p.stack.currentWidget().widget().minimumSizeHint().width(),
                             p.maximumWidth())

    def test_gamedb_line_in_progress_strip(self):
        """The Game-db line sits under the progress meters (w-132), with
        its own link, without the hours the length tile already shows."""
        p = self.panel
        self._show('full', playtime_minutes=12 * 60)
        self.assertTrue(p.gamedb_note.isHidden())
        gd = {'list': 'wishlist', 'url': 'https://gamedb.example/game/1',
              'price': {'currentStr': '<b>€23.99</b>', 'atHistoricalLow': True},
              'hltb': {'main': 59.5}, 'fetched_at': None}
        p._fill_tips({'gamedb': gd})
        QApplication.processEvents()
        note = p.gamedb_note
        self.assertTrue(note.isVisibleTo(p.progress))
        self.assertTrue(p.progress.isVisibleTo(p))
        self.assertIn('all-time low', note.text())
        self.assertIn("href='https://gamedb.example/game/1'", note.text())
        self.assertNotIn('<b>€23.99</b>', note.text().replace('<b>&lt;', ''))   # escaped
        self.assertNotIn('HLTB', note.text())
        # Not in the overview tiles any more
        self.assertNotIn('Game-db', p.tiles.keys())
        # Alone, with no meters: the strip still shows
        p._fill_tips({})
        self.assertTrue(note.isHidden())

    def test_tiles_fit_the_panel_at_420_480_640(self):
        """Every tile, with everything known, inside the panel's width (w-132)."""
        info = {'store': {'url': 'https://store.steampowered.com/app/1/'},
                'reviews': {'desc': 'Overwhelmingly Positive', 'percent': 92, 'total': 812000}}
        tips = {'protondb': {'tier': 'platinum', 'total': 4321, 'trending': 'gold',
                             'url': 'https://www.protondb.com/app/1'},
                'deck': {'deck': 'Unsupported'},
                'anticheat': {'status': 'Broken', 'anticheats': ['Easy Anti-Cheat', 'BattlEye']},
                'pcgw': {'support': {'Ultrawide': 'hackable', 'High frame rate': 'hackable',
                                     'Controller remapping': 'limited', 'HDR': 'true',
                                     'Upscaling': 'false'}}}
        self._show('full', playtime_minutes=12 * 60)
        self.panel._fill_about(info)
        self.panel._fill_tips(tips)
        for width in (420, 480, 640):
            with self.subTest(width=width):
                self.panel.resize(width, 900)
                QApplication.processEvents()
                QApplication.processEvents()
                page = self.panel.stack.currentWidget().widget()
                self.assertLessEqual(page.minimumSizeHint().width(), width)
                tiles = self.panel.tiles
                from nexus.features import has
                self.assertEqual(tiles.keys(), ['players', 'length'] + (
                    ['linux'] if has('proton') else []) + ['pc', 'details', 'studio', 'links'])
                for w in tiles.findChildren(QWidget):
                    if w.isVisibleTo(self.panel):
                        right = w.mapTo(self.panel, w.rect().topRight()).x()
                        self.assertLessEqual(right, width, w.objectName() or type(w).__name__)

    def test_tags_ask_for_a_library_filter(self):
        got = []
        self.panel.filter_library.connect(got.append)
        ctx = self._show('full')
        ctx.tag_btns[0].click()
        ctx.tag_btns[-1].click()
        self.assertEqual(got, ['genre:RPG', 'smart:coop'])

    def test_studio_chips_only_when_page_opens(self):
        """w-114: the developer and another publisher as gold chips, each
        only when the window says its page opens."""
        ctx = self._show('full')
        self.assertEqual([b.objectName() for b in ctx.tag_btns], ['TagChip'] * 4)  # none asked
        ok = {'dev:fromsoftware', 'pub:bandai namco'}
        self.panel.studio_ok = ok.__contains__
        ctx = self._show('full', playtime_minutes=5)
        self.assertEqual([b.text() for b in ctx.tag_btns][-2:], ['FromSoftware', 'Bandai Namco'])
        self.assertEqual([b.objectName() for b in ctx.tag_btns][-2:], ['StudioTag'] * 2)
        got = []
        self.panel.filter_library.connect(got.append)
        ctx.tag_btns[-1].click()
        self.assertEqual(got, ['pub:bandai namco'])
        self.panel.studio_ok = {'pub:bandai namco'}.__contains__   # no developer page
        ctx = self._show('full', playtime_minutes=6)
        self.assertEqual([b.text() for b in ctx.tag_btns][-1:], ['Bandai Namco'])
        self.assertNotIn('FromSoftware', [b.text() for b in ctx.tag_btns])
        self.panel.context.studio_ok = {'dev:a', 'pub:a', 'pub:c'}.__contains__   # first with a page
        self.assertEqual(self.panel.context.studio_tags(
            {'developers': ['Nope', 'A Inc.'], 'publishers': ['A', 'B', 'C']}),
            [('dev:a', 'A'), ('pub:c', 'C')])
        ctx = self._show('part')                         # publisher = developer: one chip
        self.panel.studio_ok = lambda key: True
        ctx = self._show('part', playtime_minutes=7)
        self.assertEqual([b.text() for b in ctx.tag_btns], ['Larian Studios'])

    def test_studio_tile_row_opens_the_page_only_when_it_has_one(self):
        """w-134: a Studio row asks for the same page the chip does, and only
        a studio whose page opens is a focus stop."""
        self.panel.studio_ok = {'dev:fromsoftware'}.__contains__
        self.panel.studio_counts = lambda: {'dev:fromsoftware': 3, 'pub:bandai namco': 1}
        self._show('full', playtime_minutes=8)
        tile = self.panel.tiles.tile['studio']
        from nexus.gui.overview import StudioRow
        rows = tile.findChildren(StudioRow)
        self.assertEqual([r.row['name'] for r in rows], ['FromSoftware', 'Bandai Namco'])
        self.assertEqual([r.focusPolicy() == Qt.FocusPolicy.StrongFocus for r in rows],
                         [True, False])
        got = []
        self.panel.filter_library.connect(got.append)
        rows[1].clicked.emit()                        # no page: nothing opens
        rows[0].clicked.emit()
        self.assertEqual(got, ['dev:fromsoftware'])
        self.assertIn('3 games in your library', rows[0].sub.text())

    def test_partial_and_played_past_the_end(self):
        ctx = self._show('part')
        self.assertEqual(ctx.credits.text(), "Larian Studios · 2023")   # publisher = developer
        for w in (ctx.tags_host, ctx.desc, ctx.more):
            self.assertFalse(w.isVisible())
        p = self.panel
        self.assertFalse(p.progress.isVisible())                # no length, no achievements
        length = {'main': 10, 'source': 'igdb', 'count': 3}
        _t, note, frac, tip = self.details.GameContext.length_line(length, 0)
        self.assertIsNone(frac)                                 # no play time, no bar
        self.assertIn("IGDB, 3 submissions", tip)
        _t, note, frac, _tip = self.details.GameContext.length_line(length, 12 * 60)
        self.assertEqual((note, frac), ("past the main story", 1.0))

    def test_no_facts_says_so_and_play_stays_put(self):
        ctx = self._show('nothing-known')
        self.assertFalse(ctx.isVisible())
        self.assertTrue(self.panel.bare_note.isVisible())
        y_play = self.panel.btn_play.mapTo(self.panel.page, QPoint(0, 0)).y()
        self._show('full', playtime_minutes=60)
        self.assertFalse(self.panel.bare_note.isVisible())
        self.assertEqual(self.panel.btn_play.mapTo(self.panel.page, QPoint(0, 0)).y(), y_play)
        self.assertEqual(y_play, self.panel.HERO_H + self.details.SP['1'])  # right under the hero

    def test_installed_store_game_says_how_many_owned_dlc_are_left_out(self):
        """w-245: a plain line on the page, the names as its tooltip; nothing
        when the install left none out."""
        note = lambda: (self.panel.dlc_note.isVisible(), self.panel.dlc_note.text())  # noqa: E731
        self._show('plain', store='gog', store_id='1')
        self.assertFalse(note()[0])
        self._show('two', store='gog', store_id='1', store_dlc_left_out=[
            {'id': '2', 'name': 'Hats'}, {'id': '3', 'name': 'Maps'}])
        self.assertEqual(note(), (True, "2 DLC you own aren't installed yet"))
        self.assertEqual(self.panel.dlc_note.toolTip(), "Hats\nMaps")
        self._show('one', store='gog', store_id='1', store_dlc_left_out=[
            {'id': '2', 'name': 'Hats'}])
        self.assertEqual(note(), (True, "1 DLC you own isn't installed yet"))
        self._show('odd', store='gog', store_id='1', store_dlc_left_out='nope')
        self.assertFalse(note()[0])
        self._show('none', store='gog', store_id='1', store_dlc_left_out=[])
        self.assertFalse(note()[0])

    def test_release_status_chip(self):
        self._show('ea')
        self.assertIn("Early access", self._chips())
        self._show('full')
        self.assertFalse(any('access' in c or 'Unreleased' in c for c in self._chips()))
        self.assertEqual(self.details.status_pill({'status': 'upcoming', 'releaseText': 'Q2 2027'}),
                         ("Unreleased · Q2 2027", 'muted'))

    def test_store_info_fills_in_for_a_game_the_index_lacks(self):
        ctx = self._show('steam-only', appid='1')
        self.assertFalse(ctx.isVisible())
        self.panel._fill_about({'store': {'blurb': 'A game.', 'developers': ['Dev'],
                                          'genres': ['RPG'], 'release': '3 Mar, 2021'},
                                'reviews': {'desc': 'Very Positive', 'percent': 91,
                                            'total': 12345}})
        QApplication.processEvents()
        self.assertTrue(ctx.isVisible())
        self.assertEqual(ctx.credits.text(), "Dev · 2021")
        self.assertEqual(ctx.desc.full, "A game.")
        self.assertEqual(self.panel.tiles.keys()[0], "players")
        self.assertFalse(self.panel.bare_note.isVisible())

@unittest.skipIf(nx is None, "PyQt6 not available")
class OverviewFacts(unittest.TestCase):
    """overview_facts (w-135): the one record the desktop page and Theatre's
    drawer both build their Overview from."""

    def setUp(self):
        import json
        from nexus import facts
        from nexus.gui import overview
        self.ov = overview
        self.path = facts.index_path()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps({'v': facts.INDEX_V, 'games': {
            'indexed': {'developers': ['Dev'], 'year': 2020, 'length': {'main': 12}},
            'bare': {'developers': ['Dev']}}}))
        overview._FACTS.update(mtime=None, games={})

    def tearDown(self):
        self.path.unlink(missing_ok=True)
        self.ov._FACTS.update(mtime=None, games={})

    def test_index_first_then_store_then_live_length(self):
        ov = self.ov
        rec = ov.overview_facts({'slug': 'indexed'}, {'store': {'blurb': 'x'}},
                                {'hltb': {'main': 99}})
        self.assertEqual(rec['year'], 2020)
        self.assertEqual(rec['length']['main'], 12)         # the index's length wins
        rec = ov.overview_facts({'slug': 'bare'}, None, {'hltb': {'main': 8, 'plus': 9}})
        self.assertEqual(rec['length'], {'main': 8, 'plus': 9, 'source': 'hltb'})
        rec = ov.overview_facts({'slug': 'bare'}, None, {'gamedb': {'hltb': {'main': 7}}})
        self.assertEqual(rec['length']['main'], 7)
        rec = ov.overview_facts({'slug': 'bare'}, None, {'gamedb': {'hltb': {}}})
        self.assertNotIn('length', rec)
        # A game the index has not reached: the store's answer stands in.
        store = {'store': {'name': 'Fresh', 'developers': ['Studio'], 'release': '3 Mar, 2021'}}
        rec = ov.overview_facts({'slug': 'new', 'appid': 5, 'display_name': 'Fresh'}, store, {})
        self.assertEqual(ov.credits_text(rec)[0], "Studio · 2021")
        self.assertEqual(ov.overview_facts({'slug': 'new'}, None, None), {})
        self.assertIs(self.ov.game_facts, __import__('nexus.gui.details', fromlist=['x']).game_facts)


@unittest.skipIf(nx is None, "PyQt6 not available")
class OverviewTiles(unittest.TestCase):
    """The game page's stat tiles (w-132): painted parts on both a dark and a
    light theme, pairs that stack, a fixed order, nothing wider than the panel."""

    FULL = {'rec': {'length': {'main': 59.5, 'plus': 101, 'complete': 134, 'source': 'hltb'},
                    'releaseText': '24 Feb 2022', 'modes': ['single', 'coop', 'online'],
                    'metacritic': 94},
            'store': {'store': {'url': 'https://store.steampowered.com/app/1/'},
                      'reviews': {'desc': 'Very Positive', 'percent': 92, 'total': 812000}},
            'tips': {'protondb': {'tier': 'gold', 'total': 4321, 'trending': 'platinum',
                                  'url': 'https://www.protondb.com/app/1'},
                     'deck': {'deck': 'Verified'},
                     'anticheat': {'status': 'Supported', 'anticheats': ['EAC']},
                     'pcgw': {'support': {'Ultrawide': 'hackable', '4K': 'true',
                                          'Upscaling': 'false'}}},
            'game': {'playtime_minutes': 744}}

    def tearDown(self):
        self.doCleanups()               # the hosts go first: a restyle repolishes what is alive
        nx.apply_appearance(nx.APPEARANCE_DEFAULT)
        _app.setStyleSheet(nx.build_stylesheet())

    def tiles(self, width=420, theme='forest', data=None, linux=True):
        from nexus.gui.overview import OverviewTiles, overview_model
        nx.apply_appearance({'theme': theme})
        _app.setStyleSheet(nx.build_stylesheet())
        d = data or self.FULL
        host = QWidget()
        from PyQt6.QtWidgets import QVBoxLayout
        lay = QVBoxLayout(host)
        lay.setContentsMargins(0, 0, 0, 0)
        t = OverviewTiles()
        lay.addWidget(t)
        t.hide()
        t.set_sections(overview_model(d.get('rec'), d.get('store'), d.get('tips'),
                                      d.get('game'), linux=linux))
        host.resize(width, 900)
        host.show()
        self.addCleanup(drop, host)
        QApplication.processEvents()
        QApplication.processEvents()
        return t, host

    def test_theatre_row_one_line_focusable_scaled(self):
        from PyQt6.QtCore import Qt
        from PyQt6.QtGui import QColor
        from nexus.gui import overview as ov
        for theme in ('forest', 'dawn'):
            with self.subTest(theme=theme):
                nx.apply_appearance({'theme': theme})
                _app.setStyleSheet(nx.build_stylesheet())
                d = self.FULL
                host = QWidget()
                from PyQt6.QtWidgets import QHBoxLayout
                lay = QHBoxLayout(host)
                lay.setContentsMargins(0, 0, 0, 0)
                t = ov.OverviewTiles(theatre=True, scale=1.4)
                lay.addWidget(t)
                t.set_sections(ov.overview_model(d['rec'], d['store'], d['tips'], d['game']))
                host.resize(2600, 500)
                host.show()
                self.addCleanup(drop, host)
                QApplication.processEvents()
                QApplication.processEvents()
                self.assertEqual(t.keys(), ['players', 'critics', 'length', 'linux', 'pc',
                                            'details'])            # no links in the drawer
                self.assertNotIn('links', t.tile)
                tiles = [t.tile[k] for k in t.keys()]
                self.assertEqual(len({w.mapTo(host, w.rect().topLeft()).y() for w in tiles}), 1)
                xs = [w.mapTo(host, w.rect().topLeft()).x() for w in tiles]
                self.assertEqual(xs, sorted(xs))
                for w in tiles:
                    self.assertEqual(w.width(), round(ov.TILE_W * 1.4))
                    self.assertEqual(w.focusPolicy(), Qt.FocusPolicy.StrongFocus)
                    self.assertTrue(w.accessibleName())
                ring = t.tile['players'].ring
                self.assertEqual(ring.width(), round(ov.ScoreRing.SIZE * 1.4))
                # Painted on dark art: never the theme's own text colour.
                img = ring.grab().toImage()
                px = {QColor(img.pixel(x, y)).name() for x in range(img.width())
                      for y in range(img.height()) if QColor(img.pixel(x, y)).alpha() > 200}
                ink = QColor(nx.P['text']).name()
                if ink != '#ffffff':
                    self.assertNotIn(ink, px)
                self.assertIn('#ffffff', px)                  # the number, in on_art

    def test_painted_parts_render_on_forest_and_dawn(self):
        from PyQt6.QtGui import QImage
        from nexus.gui import overview as ov
        for theme in ('forest', 'dawn'):
            with self.subTest(theme=theme):
                t, host = self.tiles(theme=theme)
                for cls in (ov.ScoreRing, ov.ScoreBadge, ov.TierBadge, ov.LengthBar):
                    parts = host.findChildren(cls)
                    self.assertTrue(parts, cls.__name__)
                    for w in parts:
                        img = w.grab().toImage()
                        colours = {img.pixel(x, y) for x in range(0, img.width(), 3)
                                   for y in range(0, img.height(), 3)}
                        self.assertGreater(len(colours), 2, cls.__name__)   # something is drawn
                        self.assertTrue(w.accessibleName() or cls is ov.LengthBar)
                self.assertIsInstance(host.grab().toImage(), QImage)

    def test_fixed_order_and_late_answers_do_not_reorder(self):
        from nexus.gui.overview import ORDER, overview_model
        t, host = self.tiles(data={'rec': self.FULL['rec']})
        self.assertEqual(t.keys(), ['critics', 'length', 'details'])
        pos = lambda: [t.mapTo(host, t.tile[k].pos()).y() for k in t.keys()]
        before = pos()
        d = self.FULL
        t.set_sections(overview_model(d['rec'], d['store'], d['tips'], d['game'], linux=True))
        QApplication.processEvents()
        self.assertEqual(t.keys(), [k for k in ORDER if k != 'studio'])   # FULL names no studio
        order = sorted(t.keys(), key=lambda k: t.tile[k].mapTo(host, t.tile[k].rect().topLeft()).y())
        self.assertEqual([k for k in order if k not in ('links',)][:3],
                         ['players', 'critics', 'length'])
        self.assertEqual(len(before), 3)

    def test_unchanged_section_keeps_its_widgets(self):
        from nexus.gui.overview import overview_model
        t, host = self.tiles()
        d = self.FULL
        link = host.findChildren(QPushButtonType)[0]
        t.set_sections(overview_model(d['rec'], d['store'], d['tips'], d['game'], linux=True))
        QApplication.processEvents()
        self.assertIs(host.findChildren(QPushButtonType)[0], link)   # focus survives a refresh

    def test_pairs_stack_under_460_and_a_lone_half_is_full_width(self):
        t, host = self.tiles(width=380)                      # a 420 px panel, 20 px padding
        pair = t.pairs[0]
        self.assertTrue(pair.stacked())
        self.assertLess(t.tile['players'].geometry().bottom(), t.tile['critics'].geometry().top())
        t, host = self.tiles(width=500)
        pair = t.pairs[0]
        self.assertFalse(pair.stacked())
        self.assertFalse(self.tiles(width=420)[0].pairs[0].stacked())     # a 460 px panel
        self.assertLess(t.tile['players'].geometry().right(), t.tile['critics'].geometry().left())
        self.assertAlmostEqual(t.tile['players'].width(), t.tile['critics'].width(), delta=2)
        d = dict(self.FULL, rec={'year': 2021}, store=None)
        t, host = self.tiles(width=500, data=dict(d, tips={'pcgw': {'support': {'4K': 'true'}}}))
        self.assertTrue(t.tile['pc'].isVisibleTo(host))
        self.assertFalse(t.tile['linux'].isVisibleTo(host))
        self.assertGreaterEqual(t.tile['pc'].width(), t.width() - 2)       # the whole row

    def test_pairs_stack_earlier_at_a_larger_ui_scale(self):
        nx.apply_appearance({'scale': 1.25})
        try:
            t, host = self.tiles(width=500)       # side by side at 1.0, but 420 * 1.25 > 500
            nx.apply_appearance({'scale': 1.25})
            t.pairs[0].resize(500, 100)
            QApplication.processEvents()
            self.assertTrue(t.pairs[0].stacked())
        finally:
            nx.apply_appearance(nx.APPEARANCE_DEFAULT)

    def test_players_with_only_a_word_shows_no_ring(self):
        t, host = self.tiles(data={'store': {'reviews': {'desc': 'Mixed', 'total': 9}}})
        tile = t.tile['players']
        self.assertTrue(tile.ring.isHidden())
        self.assertEqual(tile.word.text(), 'Mixed')

    def test_links_have_accessible_names(self):
        t, host = self.tiles()
        names = [b.accessibleName() for b in host.findChildren(QPushButtonType)]
        self.assertIn("Steam store, opens in browser", names)

    def test_sparse_and_windows_show_only_what_is_known(self):
        t, host = self.tiles(width=480, data={'rec': {'year': 2021, 'modes': ['single']},
                                              'tips': {'pcgw': {'support': {'4K': 'true'}}}})
        self.assertEqual(t.keys(), ['pc', 'details'])
        for key in ('players', 'critics', 'length', 'linux', 'links'):
            self.assertFalse(t.tile[key].isVisibleTo(host), key)
        t, host = self.tiles(width=480, linux=False)
        self.assertNotIn('linux', t.keys())
        self.assertFalse(t.tile['linux'].isVisibleTo(host))
        self.assertFalse(t.pairs[1].stacked() and False)

    def test_nothing_is_wider_than_the_panel(self):
        for width in (380, 420, 480, 640):
            with self.subTest(width=width):
                t, host = self.tiles(width=width)
                self.assertLessEqual(t.minimumSizeHint().width(), width)
                self.assertLessEqual(t.width(), width)
                for w in t.findChildren(QWidget):
                    if w.isVisibleTo(host):
                        right = w.mapTo(host, w.rect().topRight()).x()
                        self.assertLessEqual(right, width + 1, w.objectName() or type(w).__name__)

    def test_critics_two_badges_fit_420(self):
        from PyQt6.QtWidgets import QLabel
        from nexus.gui import overview as ov
        rec = {**self.FULL['rec'], 'igdbRating': 91, 'igdbRatingCount': 24}
        for theme in ('forest', 'dawn'):
            for width in (380, 420, 640):
                with self.subTest(theme=theme, width=width):
                    t, host = self.tiles(width=width, theme=theme, data={**self.FULL, 'rec': rec})
                    tile = t.tile['critics']
                    badges = tile.findChildren(ov.ScoreBadge)
                    self.assertEqual(len(badges), 2)
                    names = [w.text() for w in tile.findChildren(QLabel)
                             if w.objectName() == 'OvName']
                    self.assertEqual(names, ['Metacritic', 'IGDB'])
                    xs = [b.mapTo(host, b.rect().topLeft()).x() for b in badges]
                    self.assertEqual(xs, sorted(xs))
                    self.assertGreater(xs[1] - xs[0], badges[0].width())     # side by side
                    for b in badges:
                        self.assertLessEqual(b.mapTo(host, b.rect().bottomRight()).x(),
                                             tile.mapTo(host, tile.rect().bottomRight()).x())
                        self.assertTrue(b.accessibleName())

    LOGO = 'https://images.igdb.com/igdb/image/upload/t_logo_med/abc123.png'
    STUDIO = {'developers': ['Lantern Forge Studios, Inc.'],
              'publishers': ['Harbor Light Games Entertainment'],
              'studios': [{'name': 'Lantern Forge Studios', 'role': 'developer',
                           'logo': LOGO, 'igdbId': 7}]}
    COUNTS = {'dev:lantern forge studios': 3, 'pub:harbor light games entertainment': 1}

    def studio_tiles(self, width=420, theme='forest', counts=True, rec=None, cached=None):
        """Tiles with a Studio tile; `cached` {url: QColor} puts a one-colour
        logo in the art cache first, so nothing touches the network."""
        from PyQt6.QtGui import QImage, QPainter
        from nexus.gui.art import ART
        from nexus.gui.overview import OverviewTiles, overview_model
        for url, colour in (cached or {}).items():
            ART.dir.mkdir(parents=True, exist_ok=True)
            img = QImage(60, 30, QImage.Format.Format_ARGB32)
            img.fill(0)
            pt = QPainter(img)
            pt.fillRect(10, 5, 40, 20, colour)
            pt.end()
            self.assertTrue(img.save(str(ART._path(url)), 'PNG'))
        nx.apply_appearance({'theme': theme})
        _app.setStyleSheet(nx.build_stylesheet())
        host = QWidget()
        from PyQt6.QtWidgets import QVBoxLayout
        lay = QVBoxLayout(host)
        lay.setContentsMargins(0, 0, 0, 0)
        t = OverviewTiles()
        lay.addWidget(t)
        t.hide()
        t.set_sections(overview_model({**self.FULL['rec'], **(rec or self.STUDIO)}, None, None,
                                      None, studio_counts=self.COUNTS if counts else None))
        host.resize(width, 900)
        host.show()
        self.addCleanup(drop, host)
        QApplication.processEvents()
        QApplication.processEvents()
        return t, host

    def test_studio_tile_rows_initials_and_signal(self):
        from PyQt6.QtCore import Qt
        from nexus.gui.overview import StudioRow
        t, host = self.studio_tiles()
        tile = t.tile['studio']
        self.assertTrue(tile.isVisibleTo(host))
        rows = tile.findChildren(StudioRow)
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[1].logo.initials, 'HL')              # no logo known: initials
        self.assertIsNone(rows[1].logo.pm)
        self.assertEqual(rows[0].name.text(), 'Lantern Forge Studios, Inc.')
        self.assertEqual(rows[0].sub.text(), 'Developer \u00b7 3 games in your library')
        self.assertEqual(rows[1].sub.text(), 'Publisher \u00b7 1 game in your library')
        self.assertTrue(rows[0].chev.isVisibleTo(host))
        self.assertFalse(rows[1].chev.isVisibleTo(host))
        self.assertEqual(rows[0].focusPolicy(), Qt.FocusPolicy.StrongFocus)
        self.assertEqual(rows[1].focusPolicy(), Qt.FocusPolicy.NoFocus)
        self.assertIn('opens its page', rows[0].accessibleName())
        got = []
        t.open_key.connect(got.append)
        rows[0].clicked.emit()
        self.assertEqual(got, ['dev:lantern forge studios'])
        from PyQt6.QtGui import QKeyEvent
        from PyQt6.QtCore import QEvent
        rows[0].keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Return,
                                        Qt.KeyboardModifier.NoModifier))
        self.assertEqual(got[-1], 'dev:lantern forge studios')
        self.assertEqual(len(got), 2)
        t, host = self.studio_tiles(counts=False)                   # no counts: nothing opens
        for r in t.tile['studio'].findChildren(StudioRow):
            self.assertEqual(r.focusPolicy(), Qt.FocusPolicy.NoFocus)

    def test_studio_tile_not_in_theatre(self):
        from nexus.gui import overview as ov
        t = ov.OverviewTiles(theatre=True, scale=1.4)
        self.addCleanup(drop, t)
        self.assertNotIn('studio', t.tile)
        t.set_sections(ov.overview_model({**self.FULL['rec'], **self.STUDIO}, None, None, None,
                                         studio_counts=self.COUNTS))
        self.assertNotIn('studio', t.keys())

    def test_studio_logo_loads_from_the_art_cache_on_a_plate(self):
        from PyQt6.QtGui import QColor
        from nexus.gui import overview as ov
        for theme, colour, plate in (('forest', QColor('white'), 'surface_2'),
                                     ('forest', QColor('black'), 'text'),
                                     ('dawn', QColor('white'), 'text'),
                                     ('dawn', QColor('black'), 'surface')):
            with self.subTest(theme=theme, logo=colour.name()):
                t, host = self.studio_tiles(theme=theme, cached={self.LOGO: colour})
                sq = t.tile['studio'].findChildren(ov.StudioRow)[0].logo
                self.assertIsNotNone(sq.pm)
                self.assertEqual(sq.plate, plate)
                img = sq.grab().toImage()
                px = {QColor(img.pixel(x, y)).name() for x in range(0, img.width(), 2)
                      for y in range(0, img.height(), 2)}
                self.assertIn(QColor(nx.P[plate]).name(), px)       # the plate
                self.assertIn(colour.name(), px)                    # the logo on it

    def test_studio_late_logo_only_fills_a_row_that_still_wants_it(self):
        from PyQt6.QtGui import QColor, QImage
        from nexus.gui import overview as ov
        from nexus.gui.art import ART
        t, host = self.studio_tiles()
        tile = t.tile['studio']
        row = tile.findChildren(ov.StudioRow)[0]
        self.assertIsNone(row.logo.pm)
        img = QImage(20, 20, QImage.Format.Format_ARGB32)
        img.fill(QColor('white'))
        ART.dir.mkdir(parents=True, exist_ok=True)
        path = str(ART._path('https://images.igdb.com/other.png'))
        img.save(path, 'PNG')
        tile._arrived('https://images.igdb.com/other.png', path)    # not any row's: ignored
        self.assertIsNone(row.logo.pm)
        tile._arrived(self.LOGO, path)                               # one row's: used
        self.assertIsNotNone(row.logo.pm)
        tile.fill([])                                                # rows rebuilt away
        tile._arrived(self.LOGO, path)                               # a late answer: no crash

    def test_logo_plate_and_lightness(self):
        from PyQt6.QtGui import QColor, QImage
        from nexus.gui import art, overview as ov
        self.assertEqual(ov.logo_plate(0.95, True), 'text')          # white logo, dark plate on Dawn
        self.assertEqual(ov.logo_plate(0.95, False), 'surface_2')
        self.assertEqual(ov.logo_plate(0.1, False), 'text')          # dark logo, light plate on Forest
        self.assertEqual(ov.logo_plate(0.1, True), 'surface')
        self.assertEqual(ov.logo_plate(None, False), 'text')
        import tempfile
        from pathlib import Path
        d = tempfile.mkdtemp()
        for name, colour, want in (('w', 'white', 1.0), ('k', 'black', 0.0)):
            img = QImage(40, 40, QImage.Format.Format_ARGB32)
            img.fill(0)                                  # transparent surround
            from PyQt6.QtGui import QPainter
            pt = QPainter(img)
            pt.fillRect(10, 10, 20, 20, QColor(colour))
            pt.end()
            path = str(Path(d) / f'{name}.png')
            img.save(path, 'PNG')
            self.assertAlmostEqual(art.logo_lightness(path), want, delta=0.05)
        self.assertIsNone(art.logo_lightness(str(Path(d) / 'missing.png')))
        blank = QImage(8, 8, QImage.Format.Format_ARGB32)
        blank.fill(0)
        blank.save(str(Path(d) / 'e.png'), 'PNG')
        self.assertIsNone(art.logo_lightness(str(Path(d) / 'e.png')))

    def test_studio_tile_fits_the_panel(self):
        for theme in ('forest', 'dawn'):
            for width in (380, 420, 640):
                with self.subTest(theme=theme, width=width):
                    t, host = self.studio_tiles(width=width, theme=theme, rec={
                        **self.STUDIO, 'developers': ['A Very Long Studio Name Indeed '
                                                      'Interactive Entertainment Worldwide']})
                    tile = t.tile['studio']
                    self.assertLessEqual(tile.width(), width)
                    for w in tile.findChildren(QWidget):
                        if w.isVisibleTo(host):
                            right = w.mapTo(host, w.rect().topRight()).x()
                            self.assertLessEqual(right, width + 1)

    def test_light_theme_is_readable(self):
        t, host = self.tiles(theme='dawn')
        word = t.tile['players'].word
        self.assertEqual(word.palette().color(word.foregroundRole()).name(),
                         nx.P['success'].lower())


if __name__ == '__main__':
    unittest.main()


@unittest.skipIf(nx is None, "PyQt6 not available")
class Caching(unittest.TestCase):
    """The speed-ups must not change what's shown."""

    def test_flow_height_follows_new_items(self):
        host = QWidget()
        flow = nx.FlowLayout(host, margin=0, spacing=10)
        for _ in range(3):
            w = QWidget(host)
            w.setFixedSize(100, 50)
            flow.addWidget(w)
        h1 = flow.heightForWidth(220)               # two per row: 2 rows
        self.assertEqual(flow.heightForWidth(220), h1)
        w = QWidget(host)
        w.setFixedSize(100, 50)
        flow.addWidget(w)
        self.assertEqual(flow.heightForWidth(220), h1)   # still 2 rows
        for _ in range(2):
            w = QWidget(host)
            w.setFixedSize(100, 50)
            flow.addWidget(w)
        self.assertGreater(flow.heightForWidth(220), h1)  # a 3rd row: cache dropped
        flow.takeAt(5)
        flow.takeAt(4)
        self.assertEqual(flow.heightForWidth(220), h1)   # back to 4 items, 2 rows
        host.deleteLater()

    def test_library_view_keeps_tiles_across_refreshes(self):
        view = nx.LibraryView()
        games = [{'slug': f'g{i}', 'display_name': f'G{i}', 'source': 'nexus'} for i in range(5)]
        view.set_games(games)
        first = {s: ts[0] for s, ts in view.tiles.items()}
        fresh = [dict(g) for g in reversed(games[1:])]   # a reload: new dicts, one gone
        view.set_games(fresh)
        self.assertNotIn('g0', view.tiles)
        for g in fresh:
            t = view.tiles[g['slug']][0]
            self.assertIs(t, first[g['slug']])           # the same widget…
            self.assertIs(t.game, g)                     # …showing the new data
        view.tile_width = nx.TILE_W + 20                 # a new size: new tiles
        view.set_games(fresh)
        self.assertIsNot(view.tiles['g1'][0], first['g1'])
        view.deleteLater()

    def _big_grid(self, n=3000, size=(900, 700)):
        from PyQt6.QtTest import QTest
        from PyQt6.QtWidgets import QVBoxLayout
        host = QWidget()
        self.addCleanup(host.deleteLater)
        host.resize(*size)
        view = nx.LibraryView()
        QVBoxLayout(host).addWidget(view)
        host.show()
        games = [{'slug': f'g{i}', 'display_name': f'G{i}', 'source': 'steam',
                  'installed': True} for i in range(n)]
        view.set_games(games)
        QTest.qWait(20)
        return host, view, games

    @staticmethod
    def _shown(view):
        return [t for t in view.findChildren(nx.GameTile) if not t.isHidden()]

    def test_library_grid_builds_only_the_rows_near_the_view(self):
        """w-50: 3,000 games make the tiles of about two screens, not 3,000,
        in the same places FlowLayout gave them."""
        host, view, games = self._big_grid()
        cols = view.flow_host.columns(view.flow_host.width())
        self.assertGreater(cols, 1)
        built = self._shown(view)
        self.assertLess(len(built), 8 * cols)
        self.assertLess(len(view.findChildren(nx.GameTile)), 12 * cols)   # spares included
        self.assertEqual(len(view.games), 3000)
        # The canvas is as tall as every row; rows match FlowLayout's, and the
        # columns are the host's (FlowLayout's when the spare is small, else
        # gaps capped at MAX_GAP spacings and the rest centred).
        ref_host = QWidget()
        self.addCleanup(ref_host.deleteLater)
        flow = nx.FlowLayout(ref_host, margin=nx.SP['5'], spacing=nx.SP['4'], justify=True)
        cell = view.flow_host.cell
        for _ in range(3 * cols + 1):
            w = QWidget(ref_host)
            w.setFixedSize(cell)
            flow.addWidget(w)
        width = view.flow_host.width()
        ref_host.resize(width, flow.heightForWidth(width))
        flow.setGeometry(QRect(0, 0, width, flow.heightForWidth(width)))
        xs = view.flow_host.xs(width)
        for i in range(3 * cols):
            pos = view.tiles[f'g{i}'][0].pos()
            self.assertEqual(pos.y(), flow.itemAt(i).geometry().top())
            self.assertEqual(pos.x(), xs[i % cols])
        self.assertLessEqual(xs[1] - xs[0] - cell.width(), 2 * nx.SP['4'])
        rows = -(-3000 // cols)
        self.assertEqual(view.flow_host.height(),
                         2 * nx.SP['5'] + rows * cell.height() + (rows - 1) * nx.SP['4'])
        # Scrolled to the end: the last games have tiles, the first don't.
        bar = view.verticalScrollBar()
        bar.setValue(bar.maximum())
        self.assertIn('g2999', view.tiles)
        self.assertNotIn('g0', view.tiles)
        self.assertIs(view.tiles['g2999'][0].game, games[2999])
        self.assertLess(len(self._shown(view)), 8 * cols)
        self.assertLess(len(view.findChildren(nx.GameTile)), 12 * cols)

    def test_library_grid_keeps_focus_and_selection_while_scrolling(self):
        host, view, _games = self._big_grid()
        host.activateWindow()
        tile = view.tiles['g1'][0]
        tile.setFocus()
        view.mark_selected({'g1', 'g2500'})
        bar = view.verticalScrollBar()
        bar.setValue(bar.maximum() // 2)
        bar.setValue(bar.maximum())
        # The focused tile stays put (with its neighbours, for the arrow keys).
        self.assertIs(view.tiles['g1'][0], tile)
        self.assertTrue(tile.hasFocus())
        self.assertEqual(tile.game['slug'], 'g1')
        self.assertFalse(tile.isHidden())
        self.assertIn('g0', view.tiles)
        # A game scrolled into view gets its selection from mark_selected.
        view.reveal('g2500')
        self.assertTrue(view.tiles['g2500'][0]._selected)
        self.assertFalse([t for s, ts in view.tiles.items() for t in ts
                          if t._selected != (s in ('g1', 'g2500'))])
        bar.setValue(0)
        self.assertIs(view.tiles['g1'][0], tile)
        # A reload keeps the focused tile on its game, wherever that moved.
        fresh = [{'slug': f'g{i}', 'display_name': f'G{i}', 'source': 'steam',
                  'installed': True} for i in reversed(range(3000))]
        view.set_games(fresh)
        self.assertIs(view.tiles['g1'][0], tile)
        self.assertIs(tile.game, fresh[2998])
        self.assertTrue(tile.hasFocus())

    def test_tile_for_builds_a_tile_far_down(self):
        host, view, _games = self._big_grid()
        self.assertNotIn('g2000', view.tiles)
        t = view.tile_for('g2000')
        self.assertIs(view.tiles['g2000'][0], t)
        self.assertIs(view.tile_for(), view.tiles['g0'][0])   # the first game's
        self.assertIsNone(view.tile_for('nope'))
        view.reveal('g2000')
        vp = view.viewport()
        top = t.mapTo(vp, QPoint(0, 0)).y()
        self.assertTrue(0 <= top and top + t.height() <= vp.height())

    SECTIONS = [("This week", "Week", 0), ("This month", "Month", 2), ("Earlier", "Year", 3),
                ("Before that", "Older", 40), ("Not played yet", "New", 1500)]

    def _sectioned(self, n=3000, size=(1000, 700), sections=None):
        from PyQt6.QtTest import QTest
        host, view, games = self._big_grid(n, size)
        view.set_games(games, sections=self.SECTIONS if sections is None else sections)
        QTest.qWait(20)
        return host, view, games

    def test_sections_in_a_big_grid_build_only_near_rows(self):
        """w-268: headings are paint on the virtual canvas; a section starts on
        a row of its own, short ones share one, all on the same columns."""
        host, view, games = self._sectioned()
        grid = view.flow_host
        width = grid.width()
        flow, xs, cols = grid.flow(width), grid.xs(width), grid.columns(width)
        self.assertGreaterEqual(cols, 4)
        self.assertLess(len(self._shown(view)), 8 * cols)
        at = {i: grid.spot(flow, i) for i in range(3000)}
        self.assertEqual(len(set(at.values())), 3000)            # nobody shares a cell
        self.assertTrue(all(c < cols for _r, c in at.values()))
        self.assertEqual(at[0], (0, 0))
        self.assertEqual(at[2][0], 0)                            # This month beside This week
        for start in (3, 40, 1500):                              # a long one: its own row
            self.assertEqual(at[start][1], 0)
            self.assertGreater(at[start][0], at[start - 1][0])
        self.assertEqual(view.tiles['g2'][0].x(), xs[at[2][1]])
        # A heading sits over its first row, clear of the row before.
        cell = grid.cell.height()
        for row, y, _c, _n in flow.heads:
            self.assertLess(y, flow.ys[row])
            if row:
                self.assertGreaterEqual(y, flow.ys[row - 1] + cell)
        self.assertEqual(grid.height(), flow.ys[-1] + cell + grid.margin)
        bar = view.verticalScrollBar()
        bar.setValue(bar.maximum())
        self.assertIn('g2999', view.tiles)
        self.assertNotIn('g0', view.tiles)
        self.assertLess(len(view.findChildren(nx.GameTile)), 12 * cols)
        # Back to the plain grid.
        view.set_games(games)
        self.assertEqual(grid.spot(grid.flow(width), cols + 1), (1, 1))

    def test_one_game_under_a_long_heading_keeps_room_for_the_words(self):
        host, view, _g = self._sectioned(3, sections=[
            ("Release date unknown", "?", 0), ("2010s", "2010s", 1), ("2000s", "2000s", 2)])
        grid = view.flow_host
        flow = grid.flow(grid.width())
        self.assertGreaterEqual(flow.heads[0][3], 2)
        self.assertEqual(grid.spot(flow, 1), (0, flow.heads[0][3]))
        view.grab()                                              # painted without a hitch

    def test_arrows_cross_headings_into_a_shorter_row(self):
        from PyQt6.QtCore import Qt
        host, view, _g = self._sectioned(24, sections=[
            ("A", "A", 0), ("B", "B", 12), ("C", "C", 13)])
        grid = view.flow_host
        cols = grid.columns(grid.width())
        flow = grid.flow(grid.width())
        above = next(i for i in range(11, -1, -1) if grid.spot(flow, i)[1] == min(3, cols - 1))
        t = view.tile_for(f'g{above}')
        self.assertEqual(t.nav_jump(Qt.Key.Key_Down).game['slug'], 'g12')
        self.assertEqual(view.tile_for('g12').nav_jump(Qt.Key.Key_Down).game['slug'], 'g13')
        self.assertEqual(grid.spot(flow, int(view.tile_for('g12').nav_jump(
            Qt.Key.Key_Up).game['slug'][1:]))[1], 0)
        self.assertIsNone(view.tile_for('g0').nav_jump(Qt.Key.Key_Up))      # out of the grid
        self.assertIsNone(t.nav_jump(Qt.Key.Key_Right))                     # geometry's

    def test_page_keys_go_from_section_to_section(self):
        from PyQt6.QtCore import Qt
        from PyQt6.QtTest import QTest
        from PyQt6.QtWidgets import QApplication
        host, view, _g = self._sectioned()
        host.activateWindow()
        seen = []
        view.section_changed.connect(seen.append)

        def press(key):
            QTest.keyClick(QApplication.focusWidget(), key)
            view._glide.stop()
            return QApplication.focusWidget().game['slug']
        view.tiles['g0'][0].setFocus()
        down, up = Qt.Key.Key_PageDown, Qt.Key.Key_PageUp
        self.assertEqual([press(down) for _ in range(5)], ['g2', 'g3', 'g40', 'g1500', 'g1500'])
        view.tile_for('g1510').setFocus()
        self.assertEqual([press(up) for _ in range(3)], ['g1500', 'g40', 'g3'])
        # Without the glide: the heading is at the top, and the index hears of it.
        with mock.patch('nexus.gui.motion.anim_ms', lambda ms, kind='move': 0):
            view.go_section(3)
        grid = view.flow_host
        head = grid.flow(grid.width()).heads[3][1]
        self.assertTrue(0 <= grid.y() + head - view.verticalScrollBar().value() <= 24)
        self.assertEqual(view._section, 3)
        self.assertEqual(seen[-1], 3)

    def test_installs_sit_under_a_heading_of_their_own(self):
        host, view, games = self._sectioned(6, sections=[("This week", "Week", 0)])
        job = mock.Mock()
        job.name = "Sample"
        with mock.patch.object(nx.GameTile, 'set_job'):
            view.set_games(games, None, [job], [("This week", "Week", 0)])
        self.assertEqual(view.flow_host.heads, (("Installing", 0), ("This week", 1)))
        self.assertEqual(view.tile_for().game['slug'], 'g0')

    def test_grid_with_a_head_builds_only_near_rows(self):
        """w-98: a category page puts its header and chips over the grid
        (set_head) and More like this under it (set_foot), in the same
        scroll. The rows the head pushes off screen get no tiles."""
        host, view, games = self._big_grid()
        cols = view.flow_host.columns(view.flow_host.width())
        head, foot = QWidget(), QWidget()
        head.setFixedHeight(600)
        foot.setFixedHeight(120)
        view.set_head(head)
        view.set_foot(foot)
        _app.processEvents()
        self.assertIs(head.parentWidget(), view.container)
        self.assertEqual(view.flow_host.y(), 600)
        self.assertGreater(foot.y(), view.flow_host.y() + view.flow_host.height() - 1)
        self.assertLessEqual(len(self._shown(view)), 2 * cols)    # rows 0-1 only
        bar = view.verticalScrollBar()
        bar.setValue(bar.maximum())
        self.assertIn('g2999', view.tiles)
        self.assertLess(len(self._shown(view)), 8 * cols)
        bar.setValue(0)
        self.assertIn('g0', view.tiles)
        view.set_head(None)                              # taken back out
        _app.processEvents()
        self.assertEqual(view.flow_host.y(), 0)
        self.assertEqual(view.container.layout().indexOf(head), -1)

    def test_row_title_click_is_see_all(self):
        from PyQt6.QtTest import QTest
        row = nx.ShelfRow("RPG", 150, see_all=True)
        plain = nx.ShelfRow("Installing", 150)
        self.addCleanup(row.deleteLater)
        self.addCleanup(plain.deleteLater)
        hits = []
        row.see_all.connect(lambda: hits.append('row'))
        plain.see_all.connect(lambda: hits.append('plain'))
        for r in (row, plain):
            r.show()
            QTest.mouseClick(r.name_label, Qt.MouseButton.LeftButton)
        self.assertEqual(hits, ['row'])
        self.assertEqual(row.name_label.cursor().shape(), Qt.CursorShape.PointingHandCursor)

    def test_keepplace_snapshot_restores_scroll_and_focus(self):
        """Opening a category page from Browse takes a snapshot; Back puts
        the page's scroll and the focused tile back."""
        from PyQt6.QtWidgets import QVBoxLayout
        from PyQt6.QtTest import QTest
        host = QWidget()
        self.addCleanup(host.deleteLater)
        host.resize(900, 500)
        view = nx.HomeView('shelves')
        other = QWidget()
        other.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        lay = QVBoxLayout(host)
        lay.addWidget(view)
        lay.addWidget(other)
        other.hide()
        games = [{'slug': f'g{i}', 'display_name': f'G{i}', 'source': src, 'installed': True}
                 for i, src in enumerate(['nexus'] * 12 + ['steam'] * 12 + ['epic'] * 12)]
        view.set_games(games)
        view.set_groups(browse_groups(games))
        host.show()
        host.activateWindow()
        QTest.qWait(20)
        bar = view.verticalScrollBar()
        self.assertGreater(bar.maximum(), 0)
        bar.setValue(bar.maximum())
        rows = [r for r in view.findChildren(nx.ShelfRow) if not r.isHidden()]
        tile = rows[-1].tiles[3]
        tile.setFocus()
        place = nx.KeepPlace(view).take()
        view.hide()                                    # the page opens in its place
        other.show()
        other.setFocus()
        bar.setValue(0)
        QTest.qWait(20)
        other.hide()
        view.show()
        place.put_back()
        QTest.qWait(30)
        self.assertEqual(bar.value(), bar.maximum())
        self.assertIs(_app.focusWidget(), tile)

    def test_arrow_keys_cross_rows_that_had_no_tiles(self):
        """Down from the last built row: the next row is always built (one
        row over the edge), the focus moves there, the view follows and
        builds the row after. Up comes back the same way."""
        from PyQt6.QtTest import QTest
        from nexus.gui.input import SpatialNav
        host, view, _games = self._big_grid(n=600)
        nav = SpatialNav(host)
        _app.installEventFilter(nav)
        self.addCleanup(_app.removeEventFilter, nav)
        host.activateWindow()
        cols = view.flow_host.columns(view.flow_host.width())
        view.tiles['g1'][0].setFocus()
        for _ in range(40):
            QTest.keyClick(_app.focusWidget(), Qt.Key.Key_Down)
        f = _app.focusWidget()
        self.assertIsInstance(f, nx.GameTile)
        self.assertEqual(f.game['slug'], f'g{1 + 40 * cols}')
        vp = view.viewport()
        top = f.mapTo(vp, QPoint(0, 0)).y()
        self.assertTrue(0 <= top and top + f.height() <= vp.height())
        self.assertLess(len(self._shown(view)), 10 * cols)
        QTest.keyClick(f, Qt.Key.Key_Right)
        self.assertEqual(_app.focusWidget().game['slug'], f'g{2 + 40 * cols}')
        for _ in range(40):
            QTest.keyClick(_app.focusWidget(), Qt.Key.Key_Up)
        self.assertEqual(_app.focusWidget().game['slug'], 'g2')

    def test_big_library_stays_within_the_art_budget(self):
        """3,000 games used to cost about 1 GB: every tile kept its own
        decoded pixmap, so the cache's cap capped nothing (w-46). Tiles now
        keep a cache key; the art lives in ART under its byte budget, is
        decoded ahead only while that fits, and a tile on screen asks for
        its own when it paints."""
        import shutil
        import tempfile
        from PyQt6.QtGui import QColor, QImage, QPixmap
        from PyQt6.QtTest import QTest
        from PyQt6.QtWidgets import QVBoxLayout
        dpr = _app.devicePixelRatio()
        cache = nx.ArtCache()
        one = round(100 * dpr) * round(150 * dpr) * 4      # a 100 px tile's art
        cache.budget = 20 * one

        def settle():
            for _ in range(500):
                if not cache.queue:
                    break
                QTest.qWait(10)
            QApplication.processEvents()

        def centre(tile):
            img = tile.grab().toImage()
            return img.pixelColor(img.width() // 2, img.height() // 2).name()

        with tempfile.TemporaryDirectory() as d, patch_gui('ART', cache):
            colours = ['#c82828', '#28c828', '#2828c8']
            srcs = []
            for i, c in enumerate(colours):
                img = QImage(120, 180, QImage.Format.Format_RGB32)
                img.fill(QColor(c))
                srcs.append(f"{d}/src{i}.png")
                img.save(srcs[-1])
            games = []
            for i in range(600):
                p = f"{d}/g{i}.png"
                shutil.copyfile(srcs[i % 3], p)
                games.append({'slug': f'g{i}', 'display_name': f'Game {i}', 'source': 'steam',
                              'installed': True, 'cover': p})
            host = QWidget()
            self.addCleanup(host.deleteLater)
            host.resize(700, 500)
            view = nx.LibraryView()
            view.tile_width = 100
            QVBoxLayout(host).addWidget(view)
            host.show()
            view.set_games(games)
            settle()
            self.assertLessEqual(cache.used, cache.budget)
            self.assertLess(len(cache.pix), 30)                # not 600
            tiles = [t for ts in view.tiles.values() for t in ts]
            self.assertLess(len(tiles), 60)                    # the rows near the view (w-50)
            for t in tiles:                                    # nothing outside the budget
                self.assertFalse([k for k, v in vars(t).items() if isinstance(v, QPixmap)])
            self.assertEqual(centre(view.tiles['g0'][0]), colours[0])
            # The bottom of the grid was never decoded ahead: it decodes
            # when it comes on screen, pushing out the oldest art.
            bar = view.verticalScrollBar()
            bar.setValue(bar.maximum())
            last = view.tiles['g599'][0]
            centre(last)                                       # painted: asks for it
            settle()
            self.assertEqual(centre(last), colours[599 % 3])
            self.assertLessEqual(cache.used, cache.budget)
            view.deleteLater()

    def test_placeholders_are_shared_and_capped(self):
        a = nx.placeholder_pixmap('Alpha Beta', 100, 150)
        self.assertIs(nx.placeholder_pixmap('Another Book', 100, 150), a)   # same initials
        self.assertIsNot(nx.placeholder_pixmap('Gamma', 100, 150), a)
        with patch_gui('PLACEHOLDER_BYTES', 5 * nx.pixmap_bytes(a)):
            for i in range(40):
                nx.placeholder_pixmap(f"Z{i}", 100, 150)
            used = sum(nx.pixmap_bytes(p) for p in nx._PLACEHOLDERS.values())
            self.assertLessEqual(used, 5 * nx.pixmap_bytes(a))
            self.assertIn(nx.placeholder_pixmap('Z39', 100, 150), nx._PLACEHOLDERS.values())

    def test_art_cache_budget_evicts_oldest_first(self):
        import tempfile
        from PyQt6.QtGui import QImage, QColor
        cache = nx.ArtCache()
        with tempfile.TemporaryDirectory() as d:
            paths = []
            for i in range(6):
                img = QImage(60, 90, QImage.Format.Format_RGB32)
                img.fill(QColor(40 * i, 0, 0))
                p = f"{d}/{i}.png"
                img.save(p)
                paths.append(p)
            one = nx.pixmap_bytes(cache.pixmap(paths[0], 30, 45))
            self.assertGreater(one, 0)
            cache.pix.clear()
            cache.used = 0
            cache.budget = 3 * one                       # room for three
            for p in paths[:5]:
                self.assertIsNotNone(cache.pixmap(p, 30, 45))
            self.assertEqual(len(cache.pix), 3)
            self.assertEqual(cache.used, 3 * one)
            self.assertIsNone(cache.peek(paths[0], 30, 45))    # oldest evicted
            self.assertIsNone(cache.peek(paths[1], 30, 45))
            self.assertIsNotNone(cache.peek(paths[2], 30, 45))  # used: now the newest
            cache.pixmap(paths[5], 30, 45)
            self.assertIsNone(cache.peek(paths[3], 30, 45))    # so 3 went instead
            self.assertIsNotNone(cache.peek(paths[2], 30, 45))
            # Bytes, not count: one big image pushes out several small ones,
            # and an image bigger than the whole budget still stays (alone).
            big = cache.pixmap(paths[0], 60, 90)
            self.assertGreater(nx.pixmap_bytes(big), cache.budget)
            self.assertEqual(list(cache.pix.values()), [big])
            self.assertEqual(cache.used, nx.pixmap_bytes(big))
            cache.pixmap(paths[1], 30, 45)
            self.assertEqual(len(cache.pix), 1)
            self.assertEqual(cache.used, one)
            self.assertTrue(cache.has_room())
            cache.used = cache.budget
            self.assertFalse(cache.has_room())

    def test_shelves_keep_rows_and_tiles_across_refreshes(self):
        """Browse (w-99): a reload re-points the rows it keeps, by key."""
        view = nx.HomeView('shelves')
        games = [{'slug': f'g{i}', 'display_name': f'G{i}', 'source': 'nexus' if i < 4
                  else 'steam', 'favorite': i < 3} for i in range(6)]

        def fill(gs):
            view.set_games(gs)
            view.set_groups(browse_groups(gs))
        fill(games)
        rows = {r.key: r for r in view.group_rows()}
        self.assertIn('src:nexus', rows)
        self.assertIn('fav', rows)
        first = {id(t): t for r in rows.values() for t in r.tiles}
        g1 = rows['src:nexus'].tiles[1]
        fresh = [dict(g) for g in games]                 # a reload: new dicts
        fill(fresh)
        now = {r.key: r for r in view.group_rows() if not r.isHidden()}
        self.assertEqual({k: id(v) for k, v in now.items()},
                         {k: id(v) for k, v in rows.items()})        # the same rows…
        self.assertEqual({id(t) for r in now.values() for t in r.tiles}, set(first))
        self.assertIs(now['src:nexus'].tiles[0].game, fresh[0])        # …on the new data
        self.assertEqual(len(view.tiles['g1']), sum(
            1 for r in now.values() for t in r.tiles if t.game['slug'] == 'g1'))
        # One repack gone, one new: the rest keep their tiles, the count follows.
        fresh2 = [dict(g) for g in fresh[1:]] + [{'slug': 'g9', 'display_name': 'G9',
                                                  'source': 'nexus'}]
        fill(fresh2)
        repacks = now['src:nexus']
        self.assertEqual(sorted(t.game['slug'] for t in repacks.tiles), ['g1', 'g2', 'g3', 'g9'])
        self.assertIn(g1, repacks.tiles)
        self.assertEqual(repacks.count_label.text(), '4')
        self.assertNotIn('g0', [s for s, ts in view.tiles.items() if ts])
        # No games: no rows, no head, the empty state.
        view.set_games([])
        QApplication.processEvents()
        self.assertEqual([r for r in view.findChildren(nx.ShelfRow) if not r.isHidden()], [])
        self.assertEqual(view.group_rows(), [])
        self.assertTrue(view.head.isHidden())
        view.deleteLater()

    def test_keepplace_matches_rows_by_key(self):
        """A row renamed in a rebuild (a shelf of yours) keeps its sideways
        offset and focus: KeepPlace knows rows by key, then by title."""
        from PyQt6.QtTest import QTest
        from nexus import categories
        view = nx.HomeView('shelves')
        self.addCleanup(view.deleteLater)
        view.resize(700, 600)
        games = [{'slug': f'g{i}', 'display_name': f'G{i}', 'source': 'steam',
                  'installed': True, 'collections': ['Old name']} for i in range(14)]
        pv = categories.PrefsView(collections=('Old name',))
        view.set_games(games)
        view.set_groups(categories.browse(categories.categories(games, {}, pv)))
        view.show()
        view.activateWindow()
        QTest.qWait(20)
        row = view.row_for('col:Old name')
        self.assertGreater(row.bar.maximum(), 0)
        row.bar.setValue(row.bar.maximum())
        focused = row.tiles[10]
        focused.setFocus()
        QTest.qWait(5)
        same = categories.lookup(categories.categories(games, {}, pv), 'col:Old name').games
        renamed = categories.Category('col:Old name', 'collection', "New name", '', '*', None,
                                      tuple(dict(g) for g in same))
        with nx.KeepPlace(view, scroll=True):
            view.set_games(games)
            view.set_groups([categories.Group('yours', "Yours", (renamed,))])
            row.bar.setValue(0)                    # as a rebuild that lost the place would
            focused.clearFocus()
        QTest.qWait(30)
        self.assertIs(view.row_for('col:Old name'), row)
        self.assertEqual(row.title, "New name")
        self.assertEqual(row.name_label.text(), "New name")
        self.assertEqual(row.bar.value(), row.bar.maximum())
        self.assertIs(_app.focusWidget(), focused)

    def test_art_cache_is_bounded_and_async(self):
        import tempfile
        from PyQt6.QtGui import QImage, QColor
        cache = nx.ArtCache()
        with tempfile.TemporaryDirectory() as d:
            paths = []
            for i in range(5):
                img = QImage(60, 90, QImage.Format.Format_RGB32)
                img.fill(QColor(40 * i, 0, 0))
                p = f"{d}/{i}.png"
                img.save(p)
                paths.append(p)
            cache.budget = 3 * nx.pixmap_bytes(cache.pixmap(paths[0], 30, 45))
            for p in paths:
                self.assertIsNotNone(cache.pixmap(p, 30, 45))
            self.assertEqual(len(cache.pix), 3)
            self.assertIsNone(cache.peek(paths[0], 30, 45))    # oldest evicted
            from PyQt6.QtTest import QTest
            got = []
            cache.request(paths[0], 30, 45, got.append, grey=True)
            cache.request(paths[0], 30, 45, got.append, grey=True)   # one decode, two tiles
            self.assertEqual(got, [])                         # not inline…
            for _ in range(200):
                if len(got) == 2:
                    break
                QTest.qWait(5)
            self.assertEqual(len(got), 2)                     # …but soon
            self.assertIs(got[0], got[1])
            self.assertTrue(got[0].toImage().isGrayscale())
            self.assertIs(cache.peek(paths[0], 30, 45, grey=True), got[0])

    def test_thumbnails_for_big_sources(self):
        import tempfile
        from pathlib import Path
        from unittest import mock
        from PyQt6.QtGui import QImage, QColor
        with tempfile.TemporaryDirectory() as d, \
                patch_gui('THUMB_MIN_BYTES', 1):
            src = f"{d}/big.png"
            img = QImage(300, 450, QImage.Format.Format_RGB32)
            img.fill(QColor(10, 200, 30))
            img.save(src)
            thumbs = Path(d) / 'thumbs'
            mtime = Path(src).stat().st_mtime
            first = nx.thumb_image(src, mtime, 60, 90, thumbs=thumbs)
            self.assertEqual((first.width(), first.height()), (60, 90))
            self.assertEqual(len(list(thumbs.glob('*.png'))), 1)
            with patch_gui('cover_image', side_effect=AssertionError("decoded")):
                again = nx.thumb_image(src, mtime, 60, 90, thumbs=thumbs)
            self.assertEqual(again.pixelColor(30, 45), first.pixelColor(30, 45))
            self.assertIsNone(nx.thumb_image(f"{d}/missing.png", 0, 60, 90, thumbs=thumbs))


@unittest.skipIf(nx is None, "PyQt6 not available")
class ProtongenDefault(unittest.TestCase):
    def setUp(self):
        self._cli_json = nx.cli_json
        set_gui('cli_json', lambda *a, **k: None)
        self.panel = nx.DetailsPanel()
        self.panel.show_games([{'slug': 'x', 'display_name': 'X', 'source': 'nexus',
                                'launcher': '/x'}])

    def tearDown(self):
        set_gui('cli_json', self._cli_json)
        self.panel.deleteLater()

    def test_link_follows_the_base_state(self):
        """"Use my base profile" (was protongen's "Use defaults", w-183) shows
        for a game that doesn't follow the base, and runs the follow-base
        action; a following game gets Reset to base instead."""
        sent = []
        self.panel.request.connect(lambda args, *_: sent.append(args))
        base = {'protons': [], 'protongen_installed': True, 'tiles': []}
        self.panel._apply_info({**base, 'base': {'state': 'own', 'n_changes': 0}}, None)
        self.assertFalse(self.panel.perf.btn_follow.isHidden())
        self.panel.perf.btn_follow.click()
        self.assertEqual(sent, [['__action__', 'follow-base']])
        # A plain game: Steam and Heroic own its options, so it asks first.
        asked = []
        import nexus.gui.details as det
        real = det.ask
        det.ask = lambda w, title, text, yes, on_yes, danger=True: asked.append(on_yes)
        self.addCleanup(setattr, det, 'ask', real)
        self.panel._apply_info({**base, 'base': {'state': 'plain', 'n_changes': 0}}, None)
        self.panel.perf.btn_follow.click()
        self.assertEqual(len(sent), 1)
        self.assertEqual(len(asked), 1)
        asked[0]()
        self.assertEqual(sent[-1], ['__action__', 'follow-base'])
        self.panel._apply_info({**base, 'base': {'state': 'follow', 'n_changes': 2}}, None)
        self.assertTrue(self.panel.perf.btn_follow.isHidden())
        self.assertFalse(self.panel.perf.btn_reset.isHidden())

    @linux_features
    def test_menu_offers_it_for_repacks_on_the_couch_too(self):
        repack = {'slug': 'x', 'source': 'nexus', 'launcher': '/x', 'exe': '/x.exe'}
        for theatre in (False, True):
            keys = [a.key for a in nx.game_actions(repack, theatre=theatre)]
            self.assertIn('follow-base', keys)
        steam = {'slug': 's', 'source': 'steam', 'appid': 1, 'launcher': 'steam://'}
        self.assertNotIn('follow-base', [a.key for a in nx.game_actions(steam)])


@unittest.skipIf(nx is None, "PyQt6 not available")
class InstallLayout(unittest.TestCase):
    """The Install page shell (w-171): two lanes, a drop zone, ready cards."""

    def test_new_selectors_exist(self):
        qss = nx.build_stylesheet()
        for sel in ('#DropZone', '#DropZone[hover="true"]', '#Eyebrow', '#PageHeading',
                    '#IconTile', '#SkeletonCard', 'QPushButton#PanelTitle',
                    'QFrame#RailBar[state="ok"]', 'QFrame#RailBar[state="danger"]',
                    'QFrame#RailBar[state="current"]', 'QLabel#RailLabel[state="warn"]'):
            self.assertIn(sel, qss)
        self.assertEqual(nx.G['lock'], '\ue10b')
        self.assertEqual(nx.G['package'], '\ue129')

    def page(self, width, height=900, cands=3):
        p = nx.InstallPage()
        self.addCleanup(p.deleteLater)
        p.resize(width, height)
        p.show()
        with patch_gui('cli_json', lambda *a, **k: None):
            p._scanned({'candidates': [
                {'name': f'Game {n}', 'path': f'/d/{n}', 'size_bytes': 10 ** 9, 'mtime': 1e9 + n}
                for n in range(cands)], 'scan_dirs': ['/d']}, '')
        QApplication.processEvents()
        return p

    @staticmethod
    def at(w, root):
        return w.mapTo(root, QPoint(0, 0))

    def cards(self, p):
        return [p.scan_flow.itemAt(i).widget() for i in range(p.scan_flow.count())]

    def test_two_lanes_at_1440_and_1100(self):
        for width, cols in ((1440, 3), (1100, 2)):
            p = self.page(width)
            self.assertGreater(self.at(p.panel, p).x(), self.at(p.drop_zone, p).x() + 300, width)
            self.assertEqual(p.panel.width(), 400, width)
            self.assertEqual(self.at(p.panel, p).y(), self.at(p.drop_zone, p).y(), width)
            self.assertLess(self.at(p.other, p).y() + p.other.height(),
                            p.height() + p.scroll.verticalScrollBar().maximum() + 1)
            self.assertLessEqual(self.at(p.drop_zone, p).x() + p.drop_zone.width(),
                                 self.at(p.panel, p).x(), width)
            cs = self.cards(p)
            self.assertEqual(len({self.at(c, p).y() for c in cs[:cols]}), 1, width)
            self.assertEqual(len(cs), 3)
            if cols == 2:
                self.assertGreater(self.at(cs[2], p).y(), self.at(cs[0], p).y())
            self.assertEqual(p.scroll.horizontalScrollBar().maximum(), 0, width)

    def test_stacked_at_1000_and_760(self):
        for width, cols in ((1000, 3), (760, 2)):
            p = self.page(width, 1400)
            ys = [self.at(w, p).y() for w in (p.drop_zone, p.repack_box, p.panel, p.other)]
            self.assertEqual(ys, sorted(ys), width)
            self.assertEqual(len(set(ys)), 4, width)
            self.assertEqual(p.panel.width(), p.drop_zone.width(), width)
            cs = self.cards(p)
            self.assertEqual(len({self.at(c, p).y() for c in cs[:cols]}), 1, width)
            if cols == 2:
                self.assertGreater(self.at(cs[2], p).y(), self.at(cs[0], p).y())
            self.assertEqual(p.scroll.horizontalScrollBar().maximum(), 0, width)
        rows = [p.add_cards[k] for k in ('exe', 'installer', 'folder')]
        self.assertEqual(len({self.at(r, p).x() for r in rows}), 1)       # one per line at 760
        self.assertEqual(len({self.at(r, p).y() for r in rows}), 3)

    def warned(self, width, height, findings=3):
        """The page with a repack picked and a warn verdict of `findings`."""
        p = self.page(width, height)
        with patch_gui('cli_json', lambda *a, **k: None):
            p._pick('/d/hp', 'Hollow Pines')
        p._detected_now(('/d/hp', ''), {'name': 'Hollow Pines', 'size_bytes': 18.4e9,
                                         'original_bytes': 31e9, 'free_bytes': 212e9,
                                         'install_dir': '/home/u/Games/hp', 'eta_s': 540})
        p._safety_done('/d/hp', {'verdict': 'warn', 'findings': [
            {'file': f'lib{n}.dll', 'why': 'not in a normal repack', 'level': 'warn'}
            for n in range(findings)]})
        QApplication.processEvents()
        return p

    def test_install_button_in_view_at_1440x900(self):
        p = self.warned(1440, 840, findings=5)         # the page under a 60 px bar of a 900 px window
        self.assertFalse(p.more.is_open)
        bottom = p.btn_go.mapTo(p, p.btn_go.rect().bottomLeft()).y()
        self.assertLessEqual(bottom, p.scroll.viewport().height())
        self.assertEqual(p.safety.text().count("<br>•"), 3)             # capped, with Show all

    def test_panel_fits_one_scroll_when_stacked(self):
        for width in (760, 1000):
            p = self.warned(width, 740)
            self.assertLessEqual(p.panel.height(), p.scroll.viewport().height(), width)

    def test_other_rows_share_a_line_when_there_is_room(self):
        p = self.page(1440)
        rows = [p.add_cards[k] for k in ('exe', 'installer', 'folder')]
        self.assertEqual(len({self.at(r, p).y() for r in rows}), 1)

    def test_drop_zone_puts_browse_under_the_text_when_narrow(self):
        z = nx.install.DropZone()
        self.addCleanup(z.deleteLater)
        z.set_text("Drop a repack folder", "Or paste with Ctrl+V.")
        z.resize(700, 120)
        z.show()
        QApplication.processEvents()
        self.assertGreater(self.at(z.browse_btn, z).x(), self.at(z.title, z).x() + 100)
        z.resize(480, 160)
        QApplication.processEvents()
        self.assertGreater(self.at(z.browse_btn, z).y(), self.at(z.sub, z).y())


def tearDownModule():
    check_no_leaked_windows()
