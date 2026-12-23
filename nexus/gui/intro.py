"""An event's intro: a short film over the window, once after "Try it" and
again from the event's page ("Replay the intro").

The film is `assets/events/<key>/intro.webm` (silent, made by
tools/event_intro.py); `intro.webp` is its last picture, `intro.opus` its music
(tools/event_music.py), heard only with the event's sounds on (its `sounds` knob). The title over it is
drawn here, so it is sharp at any size. An event without the files has no intro.

The overlay covers the window's content, desktop or Theatre, and the page under
it stays live: nothing waits for the intro. Any key, click, wheel or controller
button ends it and does nothing else. The film needs QtMultimedia; without it,
when the file won't play, or at Reduced motion, the last picture fades in with
the title instead. Motion off and High contrast: no intro at all.

Theatre has a shorter one of its own (`theatre.webm`, tools/event_theatre.py),
the first time it opens after Nexus starts: a record comes out of its sleeve and
goes to where Theatre draws its record. It has no title and no still: without
full motion or without the film, Theatre just opens."""

import functools
import logging
import math
import random
from typing import NamedTuple

from PyQt6.QtCore import QElapsedTimer, QEvent, QRectF, Qt, QTimer, QUrl, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QImage, QPainter, QPixmap, QRegion, QWindow
from PyQt6.QtWidgets import QApplication, QWidget

from nexus import events

from . import motion
from .common import alive
from .effects import ART_DIR
from .theme import FONTS, LOOK

log = logging.getLogger(__name__)

# The film's times, in ms
FADE_IN = 350
TITLE, TITLE_FADE = 3700, 700
OUT, OUT_FADE = 5900, 700                     # the page comes through; the film ends at 5600
# The still's: Reduced motion, or no film
STILL_TITLE, STILL_OUT = 500, 2800
SKIP_FADE = 180
FIRST_FRAME = 900                             # no picture from the film by then: the still
STAGE = 0.88                                  # the share of the film's width that must show

# Theatre's: the record goes to its place, and the page comes through
GLIDE, GLIDE_TIME = 3900, 1100
THEATRE_OUT, THEATRE_FADE = 4300, 900         # the film ends at 5200
RECORD = 0.78                                 # the record in its last picture, of the height


class Show(NamedTuple):
    file: str
    title: int | None                         # when the title comes; None: no title
    out: int
    out_fade: int
    still: bool                               # may show the last picture instead


OPENING = Show('intro', TITLE, OUT, OUT_FADE, True)
THEATRE = Show('theatre', None, THEATRE_OUT, THEATRE_FADE, False)

PRESSES = (QEvent.Type.KeyPress, QEvent.Type.ShortcutOverride, QEvent.Type.Shortcut,
           QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonDblClick,
           QEvent.Type.Wheel, QEvent.Type.TouchBegin)
MODIFIERS = (Qt.Key.Key_Shift, Qt.Key.Key_Control, Qt.Key.Key_Alt, Qt.Key.Key_Meta,
             Qt.Key.Key_AltGr, Qt.Key.Key_Super_L, Qt.Key.Key_Super_R)


def files(key: str, show: Show = OPENING) -> tuple:
    """(film, last picture) of an event; None for one that isn't there."""
    return tuple(p if p.is_file() else None
                 for p in (ART_DIR / key / f'{show.file}.webm', ART_DIR / key / f'{show.file}.webp'))


def music_file(key: str, show: Show = OPENING):
    return ART_DIR / key / f'{show.file}.opus'


def has_intro(ev, show: Show = OPENING) -> bool:
    return ev is not None and any(files(ev.key, show))


def allowed(show: Show = OPENING) -> bool:
    return motion.level() in (('full', 'reduced') if show.still else ('full',)) and not LOOK['contrast']


def ease(k: float) -> float:
    k = max(0.0, min(1.0, k))
    return k * k * (3 - 2 * k)


def frame_at(ms: float, still: bool = False, show: Show = OPENING) -> tuple:
    """(picture, title, whole overlay) opacities at `ms`; the overlay's is 0 at the end."""
    title, out = (STILL_TITLE, STILL_OUT) if still else (show.title, show.out)
    return (ease(ms / FADE_IN), 0 if title is None else ease((ms - title) / TITLE_FADE),
            1 - ease((ms - out) / show.out_fade))


def picture_rect(w: int, h: int, iw: int, ih: int) -> QRectF:
    """Fill the window, but never cut the stage off at the sides."""
    scale = min(max(w / iw, h / ih), w / (iw * STAGE))
    return QRectF((w - iw * scale) / 2, (h - ih * scale) / 2, iw * scale, ih * scale)


def glide(rect: QRectF, record: QRectF, k: float) -> QRectF:
    """The picture on its way (`k` 0..1) from `rect` to where the record in its
    middle covers `record`."""
    size = math.exp(k * math.log(record.width() / (rect.height() * RECORD)))
    c = rect.center() + (record.center() - rect.center()) * k
    w, h = rect.width() * size, rect.height() * size
    return QRectF(c.x() - w / 2, c.y() - h / 2, w, h)


@functools.lru_cache(maxsize=1)
def grain() -> QPixmap:
    """Fine noise over the film: the dark glow behind the stage would show rings."""
    side, rng = 256, random.Random(15)
    dots = bytearray()
    for _ in range(side * side):
        a = rng.randrange(7)
        dots += bytes((a, a, a, a) if rng.random() < 0.5 else (0, 0, 0, a))    # premultiplied
    data = bytes(dots)                          # QImage only borrows it: copy() before it goes
    return QPixmap.fromImage(QImage(data, side, side, side * 4,
                                    QImage.Format.Format_ARGB32_Premultiplied).copy())


def second_line(ev) -> str:
    if not ev.game:
        return ''
    if not ev.release:
        return ev.game
    return f"{ev.game}  ·  {ev.release.day} {events.MONTHS[ev.release.month - 1]}"


class IntroOverlay(QWidget):
    """One showing. `cover()` puts the first dark picture up, `play()` starts;
    `finished` comes once, however it ends, and the overlay deletes itself."""
    finished = pyqtSignal()

    def __init__(self, parent: QWidget, ev, show: Show = OPENING, record=None, music=None):
        """`record`: gives the QRect of Theatre's record, or None, when asked.
        `music`: a sounds.FilmMusic, started with the film's first picture."""
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.ev, self.kind, self.record, self.music = ev, show, record, music
        self.still = motion.level() != 'full'
        self.player = self.sink = None
        self._image: QImage | None = None
        self._last = None                       # what was painted, to paint only changes
        self._skip_from = None                  # the overlay's opacity at the skip
        self._skip_clock = QElapsedTimer()
        self._over = False
        look, theme = ev.looks[0], next((t for t in ev.themes if t['key'] == ev.looks[0]['theme']), {})
        self.dark = QColor(theme.get('base', '#101014'))
        self.ink = QColor(theme.get('text', '#ffffff'))
        self.second = QColor(look['partner'] if look['partner'] != 'none' else look['accent'])
        self.clock = QElapsedTimer()
        self.timer = QTimer(self)
        self.timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.timer.setInterval(16)
        self.timer.timeout.connect(self._tick)
        parent.installEventFilter(self)
        self.hide()

    def cover(self):
        self.setGeometry(self.parentWidget().rect())
        self.show()
        self.raise_()
        QApplication.instance().installEventFilter(self)

    def play(self):
        """Start the film, or the still."""
        if self._over:
            return
        self.raise_()                           # a toast may have come since
        film = files(self.ev.key, self.kind)[0]
        if self.still or film is None or not self._start_film(film):
            self._use_still()
        else:
            QTimer.singleShot(FIRST_FRAME, lambda: alive(self) and self._film_late())

    # ---- the pictures ----
    def _start_film(self, path) -> bool:
        try:
            from PyQt6.QtMultimedia import QMediaPlayer, QVideoSink
        except ImportError:
            return False
        self.sink = QVideoSink(self)
        self.sink.videoFrameChanged.connect(self._on_frame)
        self.player = QMediaPlayer(self)        # no audio output: the film is silent
        self.player.setVideoSink(self.sink)
        self.player.errorOccurred.connect(self._film_failed)
        self.player.setSource(QUrl.fromLocalFile(str(path)))
        self.player.play()
        return True

    def _on_frame(self, frame):
        if self._over or self.still or not frame.isValid():
            return                              # the end of the film: its last picture stays
        img = frame.toImage()
        if img.isNull():
            return
        self._image = img
        if not self.timer.isActive():
            self._begin()
        self.update()

    def _film_failed(self, _error=None, text=''):
        log.warning("event intro: the film doesn't play (%s)", text)
        # not from inside the player's own signal
        QTimer.singleShot(0, lambda: alive(self) and self._film_late())

    def _film_late(self):
        if self._image is None and not self._over and not self.still:
            self._use_still()

    def _use_still(self):
        self.still = True
        self._music('stop')                     # it is the film's
        self._stop_film()
        path = files(self.ev.key, self.kind)[1] if self.kind.still else None
        self._image = QImage(str(path)) if path else QImage()
        if self._image.isNull():                # no WebP plugin and no film: nothing to show
            self._end()
            return
        self._begin()

    def _stop_film(self):
        if self.player is not None:
            self.player.stop()
            self.player.setSource(QUrl())

    # ---- time ----
    def _music(self, what: str):
        if self.music is not None and alive(self.music):
            getattr(self.music, what)()

    def _begin(self):
        if not self.still:
            self._music('play')
        self.clock.start()
        self.timer.start()

    def opacities(self) -> tuple:
        ms = self.clock.elapsed() if self.clock.isValid() else 0
        pic, title, whole = frame_at(ms, self.still, self.kind)
        if self._skip_from is not None:
            whole = self._skip_from * (1 - ease(self._skip_clock.elapsed() / SKIP_FADE))
        return pic, title, whole

    def _tick(self):
        now = self.opacities()
        if self.parentWidget().children()[-1] is not self:
            self.raise_()                       # a toast or a sheet came on top
        if now[2] <= 0:
            self._end()
        elif (now := (*now, self._glided())) != self._last:
            self._last = now
            self.update()

    def _glided(self) -> float:
        if self.record is None or not self.clock.isValid():
            return 0.0
        return ease((self.clock.elapsed() - GLIDE) / GLIDE_TIME)

    def skip(self):
        """A press: fade out from here."""
        if self._over or self._skip_from is not None:
            return
        self._skip_from = self.opacities()[2]
        self._skip_clock.start()
        self._music('fade')
        if self._image is None:                 # nothing shown yet
            self._end()

    def stop(self):
        """At once, without a fade (the window hides, a game starts)."""
        self._music('stop')
        self._end()

    def _end(self):
        if self._over:
            return
        self._over = True
        if not self.clock.isValid():            # nothing was shown: no music either
            self._music('stop')
        self.timer.stop()
        QApplication.instance().removeEventFilter(self)
        self._stop_film()
        self.hide()
        self.finished.emit()
        self.deleteLater()

    # ---- input ----
    def eventFilter(self, obj, ev):
        kind = ev.type()
        if kind == QEvent.Type.Resize and obj is self.parentWidget():
            self.setGeometry(obj.rect())
        elif kind == QEvent.Type.Hide and obj is self.window():
            self.stop()
        elif kind in PRESSES and not self._over and self._mine(obj):
            if kind in (QEvent.Type.KeyPress, QEvent.Type.ShortcutOverride) and ev.key() in MODIFIERS:
                return False
            if kind != QEvent.Type.ShortcutOverride:
                self.skip()
            ev.accept()
            return True
        return False

    def _mine(self, obj) -> bool:
        """Presses in this window only, not in another one of ours."""
        if isinstance(obj, QWidget):
            return obj.window() is self.window()
        return isinstance(obj, QWindow) and obj is self.window().windowHandle()

    # ---- painting ----
    def paintEvent(self, _ev):
        pic, title, whole = self.opacities()
        pt = QPainter(self)
        pt.setOpacity(whole)
        w, h = self.width(), self.height()
        there = self._image is not None and not self._image.isNull()
        if there:
            at = picture_rect(w, h, self._image.width(), self._image.height())
            k = self._glided()
            if k > 0 and (place := self.record()) is not None:
                at = glide(at, QRectF(place), k)
        # Under a full picture there is no dark: two layers would hide the page
        # more than the one beside it, and the picture's edge would show
        if there and pic >= 1:
            pt.setClipRegion(QRegion(self.rect()).subtracted(QRegion(at.toRect())))
        pt.fillRect(self.rect(), self.dark)
        pt.setClipping(False)
        if there:
            pt.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            pt.setOpacity(whole * pic)
            pt.drawImage(at, self._image)
            pt.setOpacity(whole)
            pt.drawTiledPixmap(self.rect(), grain())
        if title > 0:
            self._paint_title(pt, w, h, whole * title, round(h * 0.02 * (1 - title)))
        pt.end()

    def _paint_title(self, pt, w, h, alpha, drop):
        """The event's name in its display face, the game's in the plain one."""
        pt.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        pt.setOpacity(alpha)
        size = max(28, round(min(h * 0.1, w * 0.085)))
        f = QFont(FONTS.display, -1, QFont.Weight.Bold)
        f.setPixelSize(size)
        if hasattr(f, 'setVariableAxis'):       # Qt 6.7: the weight alone doesn't move Oswald's axis
            f.setVariableAxis(QFont.Tag(b'wght'), 600)
        pt.setFont(f)
        pt.setPen(self.ink)
        top = round(h * 0.04) + (0 if self.still else drop)
        pt.drawText(QRectF(0, top, w, size * 1.3), Qt.AlignmentFlag.AlignCenter, self.ev.name.upper())
        line = second_line(self.ev)
        if line:
            f = QFont(FONTS.ui)
            f.setPixelSize(max(13, round(size * 0.24)))
            pt.setFont(f)
            pt.setPen(self.second)
            pt.drawText(QRectF(0, top + size * 1.25, w, size * 0.45), Qt.AlignmentFlag.AlignCenter, line)
