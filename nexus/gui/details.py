"""The game page (details panel), docked beside the grid."""

import html
import os
import time
from datetime import datetime
from pathlib import Path

from PyQt6.QtCore import pyqtSignal, QPoint, QPointF, QRectF, Qt, QTimer, QUrl
from PyQt6.QtGui import (QBrush, QColor, QDesktopServices, QFont, QLinearGradient, QPainter,
    QPixmap, QRadialGradient, QTextLayout)
from PyQt6.QtWidgets import (QAbstractButton, QApplication, QCheckBox, QFileDialog, QFrame,
    QGridLayout, QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit, QProgressBar, QPushButton,
    QScrollArea, QSizePolicy, QStackedWidget, QVBoxLayout, QWidget)

from nexus import categories, facts, gamedb
from nexus.sources import launcher_name
from nexus.features import has

from .common import alive, HOME, MAX_NOTE
from .fmt import fmt_ago, fmt_hours, fmt_relative, fmt_size
from .motion import pulse
from .theme import G, LOOK, P, pill, PILL_H, pill_qss, R, SP
from .ticket import TicketButton


def _hero_art(game: dict) -> str | None:
    return art_source(game, HERO_KINDS)[0]


def art_tint(pm: QPixmap) -> QColor:
    """The art's average colour."""
    return pm.toImage().scaled(1, 1, Qt.AspectRatioMode.IgnoreAspectRatio,
                               Qt.TransformationMode.SmoothTransformation).pixelColor(0, 0)


def wash_color(c: QColor) -> QColor:
    """An art colour made richer, and dark (on a light theme, light) enough
    to sit behind text. Worked out at paint time, so a theme change applies."""
    h, s, v, _a = c.getHsvF()
    v = max(v, 0.85) if LOOK['light'] else min(v, 0.55)
    return QColor.fromHsvF(max(h, 0.0), min(1.0, s * 1.2), v)


class TintedPage(QWidget):
    """The details page: a soft wash of the hero art's colour behind its top,
    fading into the panel's background. Follows Appearance: Background glow
    sets its strength, and "Tint the glow with game art" off turns it off."""
    REACH = 520                                # px the wash fades over

    def __init__(self):
        super().__init__()
        self._tint = None

    def set_tint(self, color):
        self._tint = color
        self.update()

    def paintEvent(self, ev):
        strength = 0.32 * LOOK['glow'] if LOOK['art_tint'] else 0.0
        if self._tint is None or strength <= 0:
            return
        pt = QPainter(self)
        g = QLinearGradient(0, 0, 0, self.REACH)
        c0, c1 = wash_color(self._tint), wash_color(self._tint)
        c0.setAlphaF(min(0.6, strength))
        c1.setAlphaF(0.0)
        g.setColorAt(0.0, c0)
        g.setColorAt(1.0, c1)
        pt.fillRect(0, 0, self.width(), self.REACH, QBrush(g))
        pt.end()


class HeroBanner(QWidget):
    """Wide art strip across the top of the panel. The art fades out at the
    bottom and edges into whatever is behind it (the panel, tinted with the
    art's own colour by TintedPage), so it blends in instead of sitting in a
    card.

    Art and logo are decoded at about the size they're shown at, not full
    size: a 3840x1240 SteamGridDB hero cost ~30 ms on every selection (too
    big for Qt's pixmap cache, so even re-showing a game decoded it again),
    and kept at screen pixels (sharp at 125 %, no bigger than that).
    Big files decode on a worker; small ones (most) stay synchronous so the
    banner doesn't flash a placeholder; the last few stay decoded."""
    logo_changed = pyqtSignal(bool)            # a logo is (not) shown now
    tint_changed = pyqtSignal(object)          # the art's average QColor, or None

    DECODE_W = 640                             # the details panel's widest (DetailsPanel.MAX_W)
    SYNC_BYTES = 1_500_000                     # smaller decodes faster than a frame
    _RECENT: dict[tuple, QPixmap] = {}         # shared by every banner, oldest first
    RECENT_MAX = 8

    def __init__(self):
        super().__init__()
        self.setFixedHeight(200)
        self._pm = None
        self._logo = None
        self._name = ''
        self._waiting = None                   # the hero URL being downloaded for us
        self._keys = {'art': None, 'logo': None}   # (path, mtime, size) shown or on its way
        self._logo_pending = False
        # The art and logo scaled to the current size: smooth-scaling on
        # every repaint made moving through games stutter.
        self._frames: dict[str, tuple] = {}

    def has_logo(self) -> bool:
        """A logo is shown, or still decoding (so the name stays hidden)."""
        return self._logo is not None or self._logo_pending

    def _box(self, which: str) -> tuple[int, int]:
        dpr = self.devicePixelRatioF()
        w = round(max(self.DECODE_W, self.width()) * dpr)
        if which == 'art':
            return w, round(self.height() * dpr)
        return round(w * 0.62), round(self.height() * 0.42 * dpr)

    def _want(self, which: str, path: str | None):
        try:
            st = os.stat(path) if path else None
        except OSError:
            st = None
        # The art carries the worn cover screen (w-223): a look change decodes
        # it again. Logos are never screened.
        screen = ART.screen if which == 'art' else None
        key = (path, st.st_mtime_ns, st.st_size, screen) if st else None
        if key == self._keys[which]:
            return                              # already shown (or decoding)
        self._keys[which] = key
        if key is None:
            self._set(which, None)
            return
        w, h = self._box(which)
        cache = (which, key, w, h)
        if cache in self._RECENT:
            self._RECENT[cache] = self._RECENT.pop(cache)       # most recent last
            self._set(which, self._RECENT[cache])
        elif key[2] <= self.SYNC_BYTES:
            self._decoded(which, key, cache, fit_image(path, w, h, which == 'art', screen))
        else:
            self._set(which, None, pending=True)   # placeholder until it's decoded
            in_thread(lambda: fit_image(path, w, h, which == 'art', screen),
                      lambda img, _e: self._decoded(which, key, cache, img))

    def _decoded(self, which, key, cache, img):
        pm = QPixmap.fromImage(img) if img is not None else None
        if pm is not None:                      # kept even if we've moved on: going
            self._RECENT[cache] = pm            # back is then instant
            while len(self._RECENT) > self.RECENT_MAX:
                self._RECENT.pop(next(iter(self._RECENT)))
        try:
            if key != self._keys[which]:
                return                          # moved on to another game meanwhile
            self._set(which, pm)
        except RuntimeError:                    # the banner is gone
            pass

    def _set(self, which, pm, pending=False):
        if which == 'art':
            self._pm = pm
            self._frames.pop('faded', None)
            self.tint_changed.emit(art_tint(pm) if pm is not None else None)
        else:
            self._logo, self._logo_pending = pm, pending
            self.logo_changed.emit(self.has_logo())
        self._frames.pop(which, None)
        self.update()

    def set_game(self, game: dict):
        self._name = game.get('display_name', '')
        logo, _url = art_source(game, LOGO_KINDS)
        self._want('logo', logo)
        path = _hero_art(game)
        self._waiting = None
        if not path and game.get('hero_url'):
            self._waiting = game['hero_url']
            ART.fetch(self._waiting, lambda p, u=self._waiting: self._arrived(u, p))
        if not path and game.get('cover_url'):
            path = ART.cached(game['cover_url'])
        self._load(path)

    def _arrived(self, url, path):
        try:
            if url == self._waiting:            # not a game we've since moved away from
                self._waiting = None
                self._load(path)
        except RuntimeError:
            pass

    def _load(self, path):
        self._want('art', path)

    def _scaled(self, which: str, pm: QPixmap, w: int, h: int, mode) -> QPixmap:
        """pm scaled to w x h logical px, at the screen's pixels (its
        deviceIndependentSize() is the logical size)."""
        dpr = self.devicePixelRatioF()
        hit = self._frames.get(which)
        if hit is None or hit[0] != (w, h, dpr):
            s = pm.scaled(round(w * dpr), round(h * dpr), mode,
                          Qt.TransformationMode.SmoothTransformation)
            s.setDevicePixelRatio(dpr)
            hit = ((w, h, dpr), s)
            self._frames[which] = hit
        return hit[1]

    def _faded(self) -> QPixmap:
        """The art (or placeholder) at widget size with its bottom and sides
        faded to transparent; cached until the art or the size changes."""
        w, h = self.width(), self.height()
        hit = self._frames.get('faded')
        if hit is not None and hit[0] == (w, h, self._pm is None):
            return hit[1]
        dpr = self.devicePixelRatioF()
        out = QPixmap(round(w * dpr), round(h * dpr))
        out.setDevicePixelRatio(dpr)
        out.fill(Qt.GlobalColor.transparent)
        pt = QPainter(out)
        pt.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        if self._pm is not None:
            s = self._scaled('art', self._pm, w, h, Qt.AspectRatioMode.KeepAspectRatioByExpanding)
            # Hero art keeps the top (logos / faces); covers look best centred.
            pt.drawPixmap(0, -round(s.deviceIndependentSize().height() - h) // 3, s)
        else:
            pt.drawPixmap(0, 0, placeholder_pixmap(self._name, w, h))
        pt.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationIn)
        down = QLinearGradient(0, 0, 0, h)
        down.setColorAt(0.0, QColor(0, 0, 0, 255))
        down.setColorAt(0.45, QColor(0, 0, 0, 255))
        down.setColorAt(1.0, QColor(0, 0, 0, 0))
        pt.fillRect(0, 0, w, h, QBrush(down))
        across = QLinearGradient(0, 0, w, 0)
        across.setColorAt(0.0, QColor(0, 0, 0, 120))
        across.setColorAt(0.12, QColor(0, 0, 0, 255))
        across.setColorAt(0.88, QColor(0, 0, 0, 255))
        across.setColorAt(1.0, QColor(0, 0, 0, 120))
        pt.fillRect(0, 0, w, h, QBrush(across))
        pt.end()
        self._frames['faded'] = ((w, h, self._pm is None), out)
        return out

    def paintEvent(self, ev):
        pt = QPainter(self)
        pt.setRenderHint(QPainter.RenderHint.Antialiasing)
        pt.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        r = QRectF(self.rect())
        pt.drawPixmap(0, 0, self._faded())
        # A little shade under the close button and behind the logo.
        top = QLinearGradient(0, 0, 0, 56)
        top.setColorAt(0.0, QColor(0, 0, 0, 70))
        top.setColorAt(1.0, QColor(0, 0, 0, 0))
        pt.fillRect(QRectF(0, 0, r.width(), 56), QBrush(top))
        if self._logo is not None:
            lg = self._scaled('logo', self._logo, int(self.width() * 0.62),
                              int(self.height() * 0.42), Qt.AspectRatioMode.KeepAspectRatio)
            size = lg.deviceIndependentSize()
            x, y = SP['4'], round(self.height() - size.height() - SP['3'])
            if LOOK['light']:                   # light logos on a light fade: shade them
                c = QPointF(x + size.width() / 2, y + size.height() / 2)
                shade = QRadialGradient(c, max(size.width(), size.height()) * 0.75)
                shade.setColorAt(0.0, QColor(0, 0, 0, 110))
                shade.setColorAt(1.0, QColor(0, 0, 0, 0))
                pt.fillRect(self.rect(), QBrush(shade))
            pt.drawPixmap(x, y, lg)
        pt.end()


class ElideLabel(QLabel):
    """A one-line label that ends in … instead of clipping."""

    def __init__(self, text='', name=None):
        super().__init__(text)
        if name:
            self.setObjectName(name)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.setMinimumWidth(10)

    def paintEvent(self, ev):
        pt = QPainter(self)
        pt.setFont(self.font())
        pt.setPen(self.palette().color(self.foregroundRole()))
        text = self.fontMetrics().elidedText(self.text(), Qt.TextElideMode.ElideRight,
                                             self.width())
        pt.drawText(self.rect(), int(self.alignment()) | int(Qt.AlignmentFlag.AlignVCenter), text)
        pt.end()


class ClampLabel(QLabel):
    """Wrapped plain text cut to `lines` lines, the last one ending in …
    `clamped` says whether anything was cut (it changes with the width)."""
    clamped_changed = pyqtSignal(bool)

    def __init__(self, lines: int = 3, name=None):
        super().__init__()
        if name:
            self.setObjectName(name)
        self.full, self.lines, self.clamped = '', lines, False
        self.setWordWrap(True)
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)

    def set_full(self, text: str):
        self.full = text or ''
        self._clamp()

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        self._clamp()

    def _clamp(self):
        w = self.contentsRect().width()
        if w <= 10:                          # not laid out yet: the resize comes later
            self.setText(self.full)
            return
        lay = QTextLayout(self.full, self.font())
        lay.beginLayout()
        out = []
        while (ln := lay.createLine()).isValid():
            ln.setLineWidth(w)
            out.append(self.full[ln.textStart():ln.textStart() + ln.textLength()])
        lay.endLayout()
        if len(out) > self.lines:
            rest = ''.join(out[self.lines - 1:]).replace('\n', ' ')
            out = out[:self.lines - 1] + [self.fontMetrics().elidedText(
                rest, Qt.TextElideMode.ElideRight, w)]
        text = ''.join(out)
        if text != self.text():
            self.setText(text)
        cut = len(text) < len(self.full)
        self.setToolTip(self.full if cut else '')
        if cut != self.clamped:
            self.clamped = cut
            self.clamped_changed.emit(cut)

    def set_lines(self, lines: int):
        self.lines = lines
        self._clamp()


STATUS_PILLS = {'early_access': ("Early access", 'accent'), 'upcoming': ("Unreleased", 'muted'),
                'delayed': ("Delayed", 'warning'), 'cancelled': ("Cancelled", 'danger')}


def status_pill(rec: dict | None) -> tuple[str, str] | None:
    """(text, role) of the release status chip, or None for a released game."""
    pill = STATUS_PILLS.get((rec or {}).get('status'))
    if pill and rec.get('status') == 'upcoming' and rec.get('releaseText'):
        return f"Unreleased · {rec['releaseText']}", pill[1]
    return pill


class GameContext(QWidget):
    """What the game is, at the top of Overview: credits, a five-line
    description with Read more, and up to three genre tags (+ Co-op) that
    filter the Library. Built only from facts that exist: each row hides on
    its own, and with nothing known the whole block hides (w-40, w-54).
    The studios (w-114): a gold chip for the developer and a publisher that
    is another studio, each only when `studio_ok(key)` says its page opens."""
    filter_library = pyqtSignal(str)   # 'genre:<Nexus genre>', 'smart:coop', 'dev:<id>', 'pub:<id>'
    LINES = 5
    studio_ok = None                   # Callable[[str], bool] | None: the window's, set per panel

    def __init__(self):
        super().__init__()
        self.setObjectName("GameContext")
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(SP['2'])
        self.credits = ElideLabel('', "ContextCredits")
        v.addWidget(self.credits)
        self.desc = ClampLabel(self.LINES, "ContextLede")
        self.desc.clamped_changed.connect(self._sync_more)
        v.addWidget(self.desc)
        self.more = QPushButton("Read more")
        self.more.setObjectName("ContextMore")
        self.more.setCursor(Qt.CursorShape.PointingHandCursor)
        self.more.clicked.connect(self._toggle_more)
        v.addWidget(self.more, 0, Qt.AlignmentFlag.AlignLeft)
        self.expanded = False
        v.addSpacing(SP['1'])
        self.tags_host = QWidget()
        self.tags = FlowLayout(self.tags_host, margin=0, spacing=SP['1_5'])
        v.addWidget(self.tags_host)
        self.tag_btns: list[QPushButton] = []
        self._tag_keys: tuple = ()
        self.setVisible(False)

    @staticmethod
    def credits_text(rec: dict) -> tuple[str, str]:
        """overview.credits_text, kept here for the callers that ask the block."""
        return credits_text(rec)

    @staticmethod
    def length_line(length: dict, minutes: int) -> tuple[str, str, float | None, str]:
        """(text, right-hand note, fraction of the main story or None, tooltip)."""
        main, done = length.get('main'), (minutes or 0) / 60
        text = f"Main story about {main:g} h"
        if length.get('complete'):
            text += f" · everything {length['complete']:g} h"
        if length.get('source') == 'igdb':
            n = length.get('count')
            tip = "From IGDB" + (f", {int(n)} submission{'s' if n != 1 else ''}" if n else '')
        else:
            tip = "From HowLongToBeat"
        if length.get('plus'):
            tip += f"\nMain story and extras about {length['plus']:g} h"
        if done <= 0:
            return text, '', None, tip
        frac = done / main
        note = "past the main story" if frac > 1 else f"{round(100 * frac)} % of {main:g} h"
        return text, note, min(1.0, frac), tip

    def set_facts(self, rec: dict | None, blurb: str = '') -> bool:
        """Show what `rec` (a facts index record) knows, the store's `blurb`
        when it has no description; True when anything shows."""
        rec = rec or {}
        short, full = self.credits_text(rec)
        self.credits.setText(short)
        self.credits.setToolTip(full)
        self.credits.setVisible(bool(short))
        tags = [(f"genre:{g}", g) for g in (rec.get('genres') or [])[:3]]
        if 'coop' in (rec.get('modes') or []):
            tags.append(('smart:coop', "Co-op"))
        tags += self.studio_tags(rec)
        keys = tuple(tags)
        if keys != self._tag_keys:               # rebuilt only when they change: keeps focus
            clear_layout(self.tags)
            self._tag_keys, self.tag_btns = keys, []
            for key, text in tags:
                b = QPushButton(amp(text))
                studio = categories.kind_of(key) in categories.STUDIO_KINDS
                b.setObjectName("StudioTag" if studio else "TagChip")
                b.setCursor(Qt.CursorShape.PointingHandCursor)
                b.setToolTip(f"{text}'s page in the Library" if studio else
                             f"Show {'co-op' if key == 'smart:coop' else text} games "
                             "in the Library")
                b.clicked.connect(lambda _=False, k=key: self.filter_library.emit(k))
                self.tags.addWidget(b)
                self.tag_btns.append(b)
        self.tags_host.setVisible(bool(tags))
        desc = (rec.get('description') or blurb or '').strip()
        if desc != self.desc.full:
            self.expanded = False
            self.desc.lines = self.LINES
            self.desc.set_full(desc)
        self.desc.setVisible(bool(desc))
        self._sync_more()
        shown = bool(short or tags or desc)
        self.setVisible(shown)
        return shown

    def studio_tags(self, rec: dict) -> list[tuple[str, str]]:
        """[(key, name)] for the developer and the first publisher that is
        another studio, each only when its page opens (studio_ok)."""
        ok = self.studio_ok
        if ok is None:
            return []
        return [(c['key'], categories.studio_name(c['name']))
                for c in studio_credits(rec, ok, strict=True)]

    def _sync_more(self, *_):
        self.more.setText("Show less" if self.expanded else "Read more")
        self.more.setVisible(bool(self.desc.full) and (self.expanded or self.desc.clamped))

    def _toggle_more(self):
        self.expanded = not self.expanded
        self.desc.set_lines(10_000 if self.expanded else self.LINES)
        self._sync_more()


class Meter(QWidget):
    """One thin progress bar with its name and value above it: the game
    page's progress strip (Main story, Achievements; w-54)."""

    def __init__(self, title: str):
        super().__init__()
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(SP['1'])
        top = QHBoxLayout()
        top.setSpacing(SP['2'])
        self.title = label(title, "MeterLabel")
        top.addWidget(self.title)
        top.addStretch()
        self.value = label("", "MeterValue")
        top.addWidget(self.value)
        v.addLayout(top)
        self.bar = QProgressBar()
        self.bar.setObjectName("CardProgress")
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(6)
        self.bar.setRange(0, 1000)
        v.addWidget(self.bar)

    def set(self, value: str, frac: float, tip: str = ''):
        self.value.setText(value)
        self.bar.setValue(int(max(0.0, min(1.0, frac)) * 1000))
        self.setToolTip(tip)


class ShotView(QAbstractButton):
    """A screenshot or trailer still: the image cropped to fill, with
    rounded corners, a quiet placeholder until it arrives. A button, so
    the keyboard and the pad can pick it. `ratio` keeps its height to its
    width (16:9) unless it has a fixed size."""

    def __init__(self, url: str = '', ratio: float = 9 / 16):
        super().__init__()
        self.url, self.ratio = url, ratio
        self._pm: QPixmap | None = None
        self._asked = False
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        sp = QSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        sp.setHeightForWidth(True)
        self.setSizePolicy(sp)
        self.setCheckable(True)

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, w: int) -> int:
        return round(w * self.ratio)

    def sizeHint(self):
        from PyQt6.QtCore import QSize
        return QSize(160, round(160 * self.ratio))

    def set_url(self, url: str):
        if url != self.url:
            self.url, self._pm, self._asked = url, None, False
            self.update()
            if self.isVisible():
                self.load()

    def load(self):
        """Fetch and decode the image (once; called when it is on screen)."""
        if self._asked or not self.url:
            return
        self._asked = True
        path = ART.cached(self.url)
        if path:
            self._decode(path)
        else:
            ART.fetch(self.url, self._decode)

    def _decode(self, path, url=None):
        want = self.url
        ART.request(path, max(self.width(), 160), max(self.height(), 90),
                    lambda pm, u=want: self._set(u, pm))

    def _set(self, url, pm):
        if url == self.url and pm is not None:
            self._pm = pm
            self.update()

    def showEvent(self, ev):
        super().showEvent(ev)
        self.load()

    def paintEvent(self, ev):
        from PyQt6.QtGui import QPainterPath
        pt = QPainter(self)
        pt.setRenderHint(QPainter.RenderHint.Antialiasing)
        pt.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        r = QRectF(self.rect())
        clip = QPainterPath()
        clip.addRoundedRect(r, R['control'], R['control'])
        pt.setClipPath(clip)
        if self._pm is None or self._pm.isNull():
            pt.fillRect(r, QColor(P['surface_2']))
        else:
            size = self._pm.deviceIndependentSize()
            scale = max(r.width() / max(1.0, size.width()), r.height() / max(1.0, size.height()))
            w, h = size.width() * scale, size.height() * scale
            pt.drawPixmap(QRectF((r.width() - w) / 2, (r.height() - h) / 2, w, h), self._pm,
                          QRectF(self._pm.rect()))
        if self.isChecked() or self.hasFocus():
            pen = QColor(P['accent'])
            pt.setClipping(False)
            pt.setPen(pen)
            pt.setBrush(Qt.BrushStyle.NoBrush)
            pt.drawRoundedRect(r.adjusted(1, 1, -1, -1), R['control'], R['control'])
        pt.end()


class MediaStrip(QWidget):
    """The game page's Media tab (w-54): a big screenshot with the others as
    thumbnails under it (pick one to see it large), then the trailers, which
    play right here. Images load only once the tab is on screen."""
    trailer = pyqtSignal(dict)
    THUMBS = 4                                   # per row

    def __init__(self):
        super().__init__()
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(SP['3'])
        self.big = ShotView()
        self.big.setCheckable(False)
        self.big.setToolTip("Next screenshot")
        self.big.clicked.connect(lambda: self.show_shot(self.current + 1))
        v.addWidget(self.big)
        self.thumb_host = QWidget()
        self.thumb_grid = QGridLayout(self.thumb_host)
        self.thumb_grid.setContentsMargins(0, 0, 0, 0)
        self.thumb_grid.setSpacing(SP['2'])
        v.addWidget(self.thumb_host)
        self.caption = label("", "Muted")
        v.addWidget(self.caption)
        self.trailer_box = QWidget()
        tl = QVBoxLayout(self.trailer_box)
        tl.setContentsMargins(0, SP['2'], 0, 0)
        tl.setSpacing(SP['2'])
        tl.addWidget(kicker("Trailers"))
        self.trailer_rows = QVBoxLayout()
        self.trailer_rows.setSpacing(SP['2'])
        tl.addLayout(self.trailer_rows)
        v.addWidget(self.trailer_box)
        self.shots: list[str] = []
        self.trailers: list[dict] = []
        self.thumbs: list[ShotView] = []
        self.current = 0
        self.game_name = ''

    def set_media(self, shots: list[str], trailers: list[dict], game_name: str = '') -> bool:
        """Show these screenshot URLs and trailers; True when there is any."""
        shots = [u for u in shots or [] if str(u).startswith('https://')][:12]
        trailers = [t for t in trailers or [] if str(t.get('url') or '').startswith('https://')][:4]
        self.game_name = game_name
        if shots != self.shots:
            self.shots = shots
            clear_layout(self.thumb_grid)
            self.thumbs = []
            for i, url in enumerate(shots):
                t = ShotView(url)
                t.setToolTip(f"Screenshot {i + 1} of {len(shots)}")
                t.clicked.connect(lambda _=False, i=i: self.show_shot(i))
                self.thumb_grid.addWidget(t, i // self.THUMBS, i % self.THUMBS)
                self.thumbs.append(t)
            for c in range(self.THUMBS):
                self.thumb_grid.setColumnStretch(c, 1)
            self.show_shot(0)
        n = len(shots)
        self.big.setVisible(bool(shots))
        self.thumb_host.setVisible(n > 1)
        self.caption.setText(f"{n} screenshots · pick one to see it large" if n > 1 else '')
        self.caption.setVisible(n > 1)
        if [t.get('url') for t in trailers] != [t.get('url') for t in self.trailers]:
            self.trailers = trailers
            clear_layout(self.trailer_rows)
            for t in trailers:
                self.trailer_rows.addWidget(self._trailer_row(t))
        self.trailer_box.setVisible(bool(trailers))
        return bool(shots or trailers)

    def show_shot(self, i: int):
        if not self.shots:
            return
        self.current = i % len(self.shots)
        self.big.set_url(self.shots[self.current])
        for j, t in enumerate(self.thumbs):
            t.setChecked(j == self.current)

    def load(self):
        """The tab is on screen: fetch what is visible."""
        for w in (self.big, *self.thumbs):
            if not w.isHidden():
                w.load()

    def _trailer_row(self, t: dict) -> QWidget:
        row = ClickRow()
        row.setObjectName("MediaRow")
        row.setToolTip("Play the trailer here")
        h = QHBoxLayout(row)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(SP['3'])
        stack = QWidget()
        stack.setFixedSize(128, 72)
        sg = QGridLayout(stack)
        sg.setContentsMargins(0, 0, 0, 0)
        thumb = ShotView(t.get('thumb') or '')
        thumb.setCheckable(False)
        thumb.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        thumb.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        sg.addWidget(thumb, 0, 0)
        disc = QFrame()                          # a round glass disc with ▶ on it
        disc.setObjectName("MediaPlay")
        disc.setFixedSize(32, 32)
        disc.setStyleSheet(f"QFrame#MediaPlay {{ border-radius: {pill(32)}px; }}")
        dl = QHBoxLayout(disc)
        dl.setContentsMargins(0, 0, 0, 0)
        ic = icon_label(G['play'], 16, P['on_art'])
        ic.setAlignment(Qt.AlignmentFlag.AlignCenter)
        dl.addWidget(ic)
        sg.addWidget(disc, 0, 0, Qt.AlignmentFlag.AlignCenter)
        h.addWidget(stack)
        col = QVBoxLayout()
        col.setSpacing(0)
        col.addStretch()
        name = plain_label(t.get('name') or "Trailer", "MediaTitle")
        name.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        col.addWidget(name)
        col.addWidget(label("Plays here", "Muted"))
        col.addStretch()
        h.addLayout(col, 1)
        for w in row.findChildren(QLabel):
            w.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        row.clicked.connect(lambda t=t: self.trailer.emit({**t, 'game': self.game_name}))
        row.thumb = thumb
        return row


def kicker(text: str) -> QLabel:
    """A small all-caps heading inside a game page tab ("AT A GLANCE")."""
    lab = label(text.upper(), "SectionKicker")
    f = lab.font()
    f.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 1.0)
    lab.setFont(f)
    return lab


class AchievementRow(QFrame):
    """One achievement: its icon (greyed while locked), title, description
    and when it was unlocked. A locked hidden one keeps its secret."""
    ICON = 36

    def __init__(self, a: dict, scale: float = 1.0):
        super().__init__()
        self.setObjectName("AchRow")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(int(SP['2_5'] * scale))
        self.size = int(self.ICON * scale)
        self.icon = QLabel()
        self.icon.setFixedSize(self.size, self.size)
        self.icon.setStyleSheet(f"background: {P['surface_2']}; border-radius: {R['sm']}px;")
        lay.addWidget(self.icon, 0, Qt.AlignmentFlag.AlignTop)
        col = QVBoxLayout()
        col.setSpacing(0)
        secret = a.get('hidden') and not a.get('unlocked')
        title = plain_label("Hidden achievement" if secret else a.get('title', ''), None, wrap=True)
        title.setStyleSheet(f"color: {P['text'] if a.get('unlocked') else P['subtext']};"
                            f" font-weight: 500;")
        col.addWidget(title)
        desc = "Keep playing to find out." if secret else a.get('desc') or ''
        if desc:
            col.addWidget(label(desc, "Muted", wrap=True))
        lay.addLayout(col, 1)
        if a.get('time'):
            when = datetime.fromtimestamp(a['time'])
            stamp = label(fmt_relative(when.isoformat()) or '', "Muted")
            stamp.setToolTip(when.strftime('%Y-%m-%d %H:%M'))
            lay.addWidget(stamp, 0, Qt.AlignmentFlag.AlignTop)
        url = a.get('icon_url')
        if url and not secret:
            path = ART.cached(url)
            if path:
                self._show(path)
            else:
                ART.fetch(url, self._show)

    def _show(self, path):
        ART.request(path, self.size, self.size, self._set)

    def _set(self, pm):
        if pm is not None:
            self.icon.setPixmap(rounded_pixmap(pm, R['sm']))


class StatTile(QFrame):
    """One number about the game: icon, value, caption. Used in the details
    panel's stats grid."""

    def __init__(self, glyph: str, caption: str, role: str = 'accent'):
        super().__init__()
        self.setObjectName("StatTile")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(SP['2_5'], SP['2'], SP['2_5'], SP['2'])
        lay.setSpacing(SP['2_5'])
        self.icon = icon_label(glyph, 18, P[role])
        self.icon.setFixedWidth(22)
        lay.addWidget(self.icon, 0, Qt.AlignmentFlag.AlignVCenter)
        col = QVBoxLayout()
        col.setSpacing(0)
        self.value = ElideLabel("—", "StatValue")
        col.addWidget(self.value)
        self.caption = ElideLabel(caption, "StatLabel")
        col.addWidget(self.caption)
        lay.addLayout(col, 1)

    def set(self, value: str | None, caption: str | None = None, color: str | None = None,
            tip: str = ''):
        self.value.setText(value or "—")
        self.value.setStyleSheet(f"color: {color};" if color else "")
        if caption is not None:
            self.caption.setText(caption)
        self.setToolTip(tip)


# The batch panel's buttons (several games selected): key, text, tooltip.
BATCH_ACTIONS = (
    ('apply', "Re-apply settings", "Rewrite launch.sh, Steam and Heroic from each game's settings"),
    ('proton', "Set Proton…", "Play them all with one Proton build"),
    ('collection', "Add to a collection…", "Put them all in one collection"),
    ('steam', "Add to Steam", "Add a Steam shortcut for each"),
    ('heroic', "Add to Heroic", "Add each to Heroic"),
    ('follow-base', "Use my base profile", "Make each follow your base launch profile"),
    ('art', "Re-fetch artwork", "Download art again"),
    ('snapshot', "Snapshot now", "A btrfs snapshot of each (undo an update)"),
    ('move', "Move to another drive…", "Move them all to one folder"),
    ('uninstall', "Uninstall…", "Uninstall them all (saves are backed up first)"),
)
# Batch buttons that need a Linux-only feature (features.has).
BATCH_NEEDS = {'proton': 'proton', 'heroic': 'heroic', 'follow-base': 'launch_profiles',
               'snapshot': 'btrfs'}

class Disclosure(QWidget):
    """A section that opens and closes under a one-line header, so the
    panel stays compact. Each section remembers whether it was open."""
    OPEN: dict[str, bool] = {}
    toggled = pyqtSignal(bool)

    def __init__(self, key: str, title: str, glyph: str, body: QWidget, summary: str = ''):
        super().__init__()
        self.key = key
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(SP['2'])
        self.head = ClickRow()
        self.head.setObjectName("DisclosureHead")
        hl = QHBoxLayout(self.head)
        hl.setContentsMargins(SP['3'], SP['2'], SP['2_5'], SP['2'])
        hl.setSpacing(SP['2_5'])
        hl.addWidget(icon_label(glyph, 16, P['accent']))
        t = plain_label(title, None)
        t.setStyleSheet(f"color: {P['text']}; font-weight: 500;")
        hl.addWidget(t)
        self.summary = label(summary, "Muted")
        self.summary.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.summary.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        hl.addWidget(self.summary, 1)
        self.chev = icon_label(G['chevron_down'], 16, P['muted'])
        hl.addWidget(self.chev)
        for w in self.head.findChildren(QLabel):
            w.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.head.clicked.connect(lambda: self.set_open(not self.is_open))
        lay.addWidget(self.head)
        self.body = body
        lay.addWidget(body)
        self.set_open(self.OPEN.get(key, False), remember=False)

    @property
    def is_open(self) -> bool:
        return not self.body.isHidden()

    def set_open(self, on: bool, remember: bool = True):
        self.body.setVisible(on)
        self.chev.setText(G['chevron_up'] if on else G['chevron_down'])
        if remember:
            Disclosure.OPEN[self.key] = on
        self.toggled.emit(on)

    def set_summary(self, text: str):
        self.summary.setText(text)


class StatChip(QFrame):
    def __init__(self, caption):
        super().__init__()
        self.setObjectName("StatChip")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(SP['2_5'], SP['2'], SP['2_5'], SP['2'])
        lay.setSpacing(0)
        lay.addWidget(label(caption, "StatLabel"))
        self.value = label("—", "StatValue")
        lay.addWidget(self.value)

    def set(self, text):
        self.value.setText(text or "—")


class DetailsPanel(QFrame):
    """One game, with one clear focus (w-54): the hero, Play, a quiet fact
    line and your progress, then four tabs for everything else: Overview
    (what the game is), Media, Achievements and Manage (launch settings,
    files, troubleshooting). With several tiles selected it becomes a
    batch-actions panel instead.

    Changes are CLI jobs (emitted via `request`) so they land in launch.sh,
    Steam and Heroic exactly as the command line does it."""
    request = pyqtSignal(list, str, bool, str)   # (args, title, needs_steam, kind)
    play = pyqtSignal(dict)
    menu = pyqtSignal(dict, QPoint)
    closed = pyqtSignal()
    # Whether a studio's page opens (w-114, the window's _studio_page_ok):
    # the game page's studio chips show only then.
    studio_ok = None
    studio_counts = None                         # Callable[[], dict] | None: {studio key: games}
    toast = pyqtSignal(str, str)
    trailer = pyqtSignal(dict)                   # play a store trailer
    reveal = pyqtSignal(str)                     # show another library game
    notes_changed = pyqtSignal(str, str)         # (slug, text)
    filter_library = pyqtSignal(str)             # a context tag: 'genre:RPG', 'smart:coop'

    # Width: by default 30 % of the window, 440-560 px; a drag may go 420-640
    # (win_library._selection_changed). Library keeps 4 columns at 1366 px
    # and 6 at 1920.
    MIN_W, MAX_W = 420, 640
    HERO_H = 232
    TABS = (('overview', "Overview"), ('media', "Media"), ('achievements', "Achievements"),
            ('manage', "Manage"))

    @staticmethod
    def default_width(window_w: int) -> int:
        return max(440, min(560, round(window_w * 0.30)))

    def __init__(self):
        super().__init__()
        self.setObjectName("Details")
        self.setMinimumWidth(self.MIN_W)
        self.setMaximumWidth(self.MAX_W)
        self.game: dict = {}
        self.games: list[dict] = []
        self.info: dict = {}
        self._info_query = None
        self._built = False

    def __getattr__(self, name):
        # Python asks here only for a name that isn't set: before _build()
        # that's every widget and its state. Build them, then look again.
        if name.startswith('__') or self.__dict__.get('_built', True):
            raise AttributeError(name)
        self._build()
        return getattr(self, name)

    def _build(self):
        """The panel's widgets: made the first time a game is shown (or
        anything reaches for one of them), not with the window, which saves
        start-up ~15 ms (offscreen, Linux) that most sessions spend later."""
        if self._built:
            return
        self._built = True
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        self.stack = QStackedWidget()
        root.addWidget(self.stack)

        # ---- single game ----
        page = TintedPage()
        self.page = page
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(page)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll = scroll
        self.stack.addWidget(scroll)
        # The hero runs edge to edge; everything under it keeps the margins.
        bleed = QVBoxLayout(page)
        bleed.setContentsMargins(0, 0, 0, SP['5'])
        bleed.setSpacing(0)
        lay = QVBoxLayout()
        lay.setContentsMargins(SP['5'], SP['1'], SP['5'], 0)
        lay.setSpacing(SP['3'])

        # ---- header: art, logo (or the name), the pills that matter now ----
        hero_wrap = QWidget()
        hw = QGridLayout(hero_wrap)
        hw.setContentsMargins(0, 0, 0, 0)
        self.hero = HeroBanner()
        self.hero.setFixedHeight(self.HERO_H)
        self.hero.logo_changed.connect(lambda shown: self.name.setVisible(not shown))
        hw.addWidget(self.hero, 0, 0)
        self.hero.tint_changed.connect(page.set_tint)
        corner = QWidget()                      # the art is edge to edge; these aren't
        cl = QHBoxLayout(corner)
        cl.setContentsMargins(SP['4'], SP['3'], SP['3'], 0)
        cl.setSpacing(SP['2'])
        self.chips_host = QWidget()
        self.chips = FlowLayout(self.chips_host, margin=0, spacing=SP['1_5'])
        cl.addWidget(self.chips_host, 1, Qt.AlignmentFlag.AlignVCenter)
        close = icon_button(G['close'], "Close (Esc)", 28, "TileMore")
        close.clicked.connect(self.closed)
        cl.addWidget(close, 0, Qt.AlignmentFlag.AlignTop)
        hw.addWidget(corner, 0, 0, Qt.AlignmentFlag.AlignTop)
        name_box = QWidget()
        nl = QVBoxLayout(name_box)
        nl.setContentsMargins(SP['5'], 0, SP['5'], SP['3'])
        self.name = plain_label("", "HeroName", wrap=True)
        self.name.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        nl.addWidget(self.name)
        hw.addWidget(name_box, 0, 0, Qt.AlignmentFlag.AlignBottom)
        bleed.addWidget(hero_wrap)
        bleed.addLayout(lay)

        # ---- the one action, at the same height for every game ----
        prow = QHBoxLayout()
        prow.setSpacing(SP['2'])
        self.btn_play = TicketButton("Play", game=lambda: self.game)
        set_glyph_icon(self.btn_play, G['play'], 18, 'on_accent', hover_role=None)
        self.btn_play.setFixedHeight(46)
        self.btn_play.clicked.connect(lambda: self.play.emit(self.game))
        prow.addWidget(self.btn_play, 1)
        self.btn_fav = icon_button(G['star_outline'], "Add to favourites", 46, "QuickAction",
                                   round_=True)
        self.btn_fav.clicked.connect(lambda: self._act('favorite'))
        prow.addWidget(self.btn_fav)
        more = icon_button(G['more'], "Every action for this game", 46, "QuickAction",
                           round_=True)
        more.clicked.connect(self._emit_menu)
        prow.addWidget(more)
        self.btn_more = more
        lay.addLayout(prow)

        # ---- one quiet line instead of a grid of tiles ----
        self.facts_line = ElideLabel('', "FactLine")
        lay.addWidget(self.facts_line)

        # ---- your progress: the story and the achievements, side by side ----
        self.progress = QWidget()
        pv = QVBoxLayout(self.progress)
        pv.setContentsMargins(0, SP['1'], 0, 0)
        pv.setSpacing(SP['2'])
        pl = QHBoxLayout()
        pl.setSpacing(SP['5'])
        self.meter_story = Meter("Main story")
        self.meter_ach = Meter("Achievements")
        pl.addWidget(self.meter_story, 1)
        pl.addWidget(self.meter_ach, 1)
        pv.addLayout(pl)
        # Game-db's line (wishlist price, release countdown, status), full width.
        self.gamedb_note = label('', "MeterNote", wrap=True)
        self.gamedb_note.setTextFormat(Qt.TextFormat.RichText)
        self.gamedb_note.setOpenExternalLinks(True)
        self.gamedb_note.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.gamedb_note.setVisible(False)
        pv.addWidget(self.gamedb_note)
        self.progress.setVisible(False)
        lay.addWidget(self.progress)

        # Inline uninstall confirmation (replaces the old modal message box).
        self.confirm = QFrame()
        self.confirm.setObjectName("DangerBar")
        cl = QVBoxLayout(self.confirm)
        cl.setContentsMargins(SP['3'], SP['2_5'], SP['3'], SP['2_5'])
        self.confirm_text = label("", wrap=True)
        cl.addWidget(self.confirm_text)
        self.confirm_backup = QCheckBox("Back up save-game files first, if any are found")
        self.confirm_backup.setChecked(True)
        if not has('save_backup'):
            self.confirm_backup.hide()
        cl.addWidget(self.confirm_backup)
        # Snapshots hold copies of the saves: kept unless ticked; shown only
        # when the game has some (ask_uninstall asks the CLI).
        self.confirm_snaps = QCheckBox("")
        self.confirm_snaps.hide()
        cl.addWidget(self.confirm_snaps)
        crow = QHBoxLayout()
        crow.addStretch()
        keep = QPushButton("Keep it")
        keep.clicked.connect(lambda: self.confirm.setVisible(False))
        gone = QPushButton("Uninstall")
        gone.setObjectName("DangerSolid")
        gone.clicked.connect(self._do_uninstall)
        crow.addWidget(keep)
        crow.addWidget(gone)
        cl.addLayout(crow)
        self.confirm.setVisible(False)
        lay.addWidget(self.confirm)
        self.pg_notice = self._pg_notice()
        lay.addWidget(self.pg_notice)        # protongen drift: always in view
        self.ac_notice = label("", None, wrap=True)
        self.ac_notice.setObjectName("DangerBar")
        self.ac_notice.setContentsMargins(SP['3'], SP['2'], SP['3'], SP['2'])
        self.ac_notice.setVisible(False)
        lay.addWidget(self.ac_notice)        # online play broken: always in view

        # State the tabs' fills share.
        self._dirty: set[str] = set()
        self._launch_full = False            # a Linux repack: the whole Launch section
        self._sent = False                   # applied; waiting for the jobs to finish
        self._was_busy = False
        self._base = {'proton': '', 'via': 'nexus'}
        self._store: dict = {}
        self._tips: dict = {}
        self._snap_at = (None, 0.0)
        self._ach_for = None
        self._tips_query = None
        self._notes_for = None

        # ---- the switch: four tabs, the ones with nothing to show hidden ----
        lay.addSpacing(SP['2'])
        self.tabs = SegmentedControl('underline', 38)
        for key, text in self.TABS:
            self.tabs.add(key, text)
        self.tabs.set_current('overview', animate=False)
        self.tabs.changed.connect(self.show_tab)
        self.tabs_rule = QFrame()
        self.tabs_rule.setObjectName("SmartRule")
        self.tabs_rule.setFixedHeight(1)
        lay.addWidget(self.tabs)
        lay.addWidget(self.tabs_rule)
        lay.addSpacing(SP['2'])
        # Tab bodies are shown and hidden inside the one scroll area (not a
        # QStackedWidget, which is as tall as its tallest page).
        self.tab_bodies = {'overview': self._overview_tab(), 'media': self._media_tab(),
                           'achievements': self._achievements_tab(),
                           'manage': self._manage_tab()}
        for key, w in self.tab_bodies.items():
            lay.addWidget(w)                     # parent first: a parentless show is a window
            w.setVisible(key == 'overview')
        lay.addStretch()
        FRIENDS.changed.connect(self._friends_changed)

        # ---- batch (several selected) ----
        batch = QWidget()
        bl = QVBoxLayout(batch)
        bl.setContentsMargins(SP['4'], SP['4'], SP['4'], SP['4'])
        bl.setSpacing(SP['3'])
        bhead = QHBoxLayout()
        self.batch_title = label("", "PageTitle")
        bhead.addWidget(self.batch_title, 1)
        bclose = icon_button(G['close'], "Clear selection (Esc)", 28, "Ghost")
        bclose.clicked.connect(self.closed)
        bhead.addWidget(bclose)
        bl.addLayout(bhead)
        self.batch_names = label("", "Muted", wrap=True)
        bl.addWidget(self.batch_names)
        # What can be done to all of them; the window gates each game (busy,
        # running) and offers only what applies to the whole selection.
        self.batch_btns: dict[str, QPushButton] = {}
        for key, text, tip in BATCH_ACTIONS:
            b = QPushButton(text)
            b.setToolTip(tip)
            b.clicked.connect(lambda _=False, k=key: self.request.emit(
                ['__batch__', k], '', False, 'action'))
            if key == 'uninstall':
                b.setObjectName("Danger")
            bl.addWidget(b)
            self.batch_btns[key] = b
        bl.addStretch()
        self.stack.addWidget(batch)

    # ---- tabs ----
    @staticmethod
    def _column(spacing: int = SP['3']) -> tuple[QWidget, QVBoxLayout]:
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(spacing)
        return w, v

    def _overview_tab(self) -> QWidget:
        """Overview: what the game is (credits, description, genres), the
        facts at a glance, more like this, and your notes."""
        w, v = self._column(SP['4'])
        self.context = GameContext()
        self.context.filter_library.connect(self.filter_library)
        v.addWidget(self.context)
        # Owned DLC an install left out (w-245): a plain line, hidden when none.
        self.dlc_note = QPushButton("")
        self.dlc_note.setObjectName("ContextMore")
        self.dlc_note.setCursor(Qt.CursorShape.PointingHandCursor)
        set_glyph_icon(self.dlc_note, G['puzzle'], 14, 'accent', hover_role=None)
        self.dlc_note.clicked.connect(lambda: self.open_section('dlc'))     # w-249: it opens Manage → DLC
        self.dlc_note.setVisible(False)
        v.addWidget(self.dlc_note, 0, Qt.AlignmentFlag.AlignLeft)
        # Friends who own it (w-81): hidden until there is something to say.
        self.friends_box = FriendsBlock()
        v.addWidget(self.friends_box)
        # The stat tiles (w-132): added to the layout first, hidden after, so
        # none ever shows as a window of its own.
        self.tiles = OverviewTiles()
        self.tiles.open_key.connect(self._open_studio)
        v.addWidget(self.tiles)
        self.tiles.hide()
        self.similar_box, sv = self._column(SP['2'])
        sv.addWidget(kicker("More like this"))
        host = QWidget()
        self.similar = FlowLayout(host, margin=0, spacing=SP['1_5'])
        sv.addWidget(host)
        self.similar_box.setVisible(False)
        v.addWidget(self.similar_box)
        self.bare_note = label("Nothing known about this game yet. Its description, reviews "
                               "and screenshots show here once Nexus has matched it.", "Muted",
                               wrap=True)
        self.bare_note.setVisible(False)
        v.addWidget(self.bare_note)
        # Notes: yours, saved as you type (a second after you stop).
        self.notes_link = QPushButton("Add a note")
        self.notes_link.setObjectName("ContextMore")
        self.notes_link.setCursor(Qt.CursorShape.PointingHandCursor)
        set_glyph_icon(self.notes_link, G['pencil'], 14, 'accent', hover_role=None)
        self.notes_link.clicked.connect(lambda: self.open_section('notes'))
        v.addWidget(self.notes_link, 0, Qt.AlignmentFlag.AlignLeft)
        self.notes_box, nv = self._column(SP['2'])
        nv.addWidget(kicker("Notes"))
        self.notes_edit = QPlainTextEdit()
        self.notes_edit.setPlaceholderText("Where you left off, settings that worked, "
                                           "a code to remember…")
        self.notes_edit.setFixedHeight(120)
        nv.addWidget(self.notes_edit)
        self.notes_box.setVisible(False)
        v.addWidget(self.notes_box)
        self._notes_timer = QTimer(self)
        self._notes_timer.setSingleShot(True)
        self._notes_timer.setInterval(1000)
        self._notes_timer.timeout.connect(self._save_notes)
        self.notes_edit.textChanged.connect(self._notes_timer.start)
        return w

    def _media_tab(self) -> QWidget:
        self.media = MediaStrip()
        self.media.trailer.connect(self.trailer)
        return self.media

    def _achievements_tab(self) -> QWidget:
        """Achievements: recently unlocked, then still to get (loaded when the
        tab opens)."""
        self.ach_body = QWidget()
        self.ach_rows = QVBoxLayout(self.ach_body)
        self.ach_rows.setContentsMargins(0, 0, 0, 0)
        self.ach_rows.setSpacing(SP['2'])
        return self.ach_body

    def _manage_tab(self) -> QWidget:
        """Manage: Steam's own tools for a Steam game, then the sections
        (Launch with its Apply bar, Game and files, Troubleshoot)."""
        w, v = self._column(SP['2'])
        self.steam_tools = QWidget()
        tl = FlowLayout(self.steam_tools, margin=0, spacing=SP['2'])
        self.tool_btns: dict[str, QPushButton] = {}
        for glyph, text, act in ((G['steam'], "Open in Steam", 'steam-page'),
                                 (G['settings'], "Steam properties", 'steam-props'),
                                 (G['wrench'], "Tune in protongen", 'protongen')):
            b = QPushButton(text)
            b.setObjectName("ToolRow")
            set_glyph_icon(b, glyph, 15, 'accent')
            b.clicked.connect(lambda _=False, a=act: self._act(a))
            tl.addWidget(b)
            self.tool_btns[act] = b
        self.steam_tools.setVisible(False)
        v.addWidget(self.steam_tools)
        self.sec_launch = Disclosure('launch', "Launch", G['tune'], self._launch_tab())
        self.sec_dlc = Disclosure('dlc', "DLC", G['puzzle'], self._dlc_tab())
        self.sec_dlc.toggled.connect(lambda on: on and self._load_dlc())
        self.sec_dlc.setVisible(False)
        self.sec_files = Disclosure('files', "Game and files", G['folder'], self._files_tab())
        self.sec_files.toggled.connect(
            lambda on: on and not self.snap_box.isHidden() and self._load_snapshots(force=True))
        self.sec_trouble = Disclosure('troubleshoot', "Troubleshoot", G['wrench'],
                                      self._logs_tab())
        self.sec_trouble.toggled.connect(lambda on: on and self._load_log())
        self.sections = QVBoxLayout()
        self.sections.setSpacing(SP['2'])
        for sec in (self.sec_launch, self.sec_dlc, self.sec_files, self.sec_trouble):
            self.sections.addWidget(sec)
        v.addLayout(self.sections)
        return w

    def show_tab(self, key: str):
        """Show one tab's body; a hidden tab falls back to Overview."""
        if key not in self.tab_bodies or self.tabs.item(key).isHidden():
            key = 'overview'
        if self.tabs.current() != key:
            self.tabs.set_current(key, animate=self.isVisible())
        for k, w in self.tab_bodies.items():
            w.setVisible(k == key)
        if key == 'achievements':
            self._load_achievements()
        elif key == 'media':
            self.media.load()

    def current_tab(self) -> str:
        return self.tabs.current()

    def _sync_tabs(self):
        """Each tab only when it has something; the bar itself only when
        there is more than one."""
        g = self.game
        shown = {'overview': True,
                 'media': bool(self.media.shots or self.media.trailers),
                 'achievements': self._ach() is not None,
                 'manage': not (self.steam_tools.isHidden() and self.sec_launch.isHidden()
                                and self.sec_dlc.isHidden()
                                and self.sec_files.isHidden() and self.sec_trouble.isHidden())}
        for key, on in shown.items():
            if self.tabs.item(key).isHidden() == on:
                self.tabs.set_item_visible(key, on)
        many = sum(shown.values()) > 1
        self.tabs.setVisible(many)
        self.tabs_rule.setVisible(many)
        if not shown.get(self.tabs.current()) and g:
            self.show_tab('overview')

    def _ach(self) -> tuple[int, int] | None:
        """(unlocked, total) for a game whose achievements Nexus can list."""
        g = self.game
        ach = g.get('achievements') if g.get('source', 'nexus') in ('steam', 'nexus') else None
        return (int(ach[0]), int(ach[1])) if ach and len(ach) == 2 and ach[1] else None

    def _row(self, lay, title):
        row = QHBoxLayout()
        row.setSpacing(SP['2'])
        name = label(title)
        name.setMinimumWidth(78)
        name.setStyleSheet(f"color: {P['muted']};")
        row.addWidget(name, 0, Qt.AlignmentFlag.AlignTop)
        val = label("", wrap=True)
        # Never let a value widen the panel; long ones wrap via soft_wrap().
        val.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        val.setMinimumWidth(0)
        row.addWidget(val, 1)
        lay.addLayout(row)
        return row, val

    @staticmethod
    def _body(margin_top: int = SP['3']) -> tuple[QWidget, QVBoxLayout]:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(SP['1'], margin_top, SP['1'], SP['1'])
        lay.setSpacing(SP['3'])
        return w, lay

    def _pg_notice(self) -> QFrame:
        """protongen drift notice with the fix right there."""
        box = QFrame()
        box.setObjectName("Card")
        pl = QVBoxLayout(box)
        pl.setContentsMargins(SP['3'], SP['2_5'], SP['3'], SP['2_5'])
        self.pg_notice_text = label("", wrap=True)
        pl.addWidget(self.pg_notice_text)
        prow = QHBoxLayout()
        prow.addStretch()
        pull = QPushButton("Pull from protongen")
        pull.clicked.connect(self._pull_protongen)
        prow.addWidget(pull)
        pl.addLayout(prow)
        box.setVisible(False)
        return box

    def _files_tab(self):
        """Game and files: what the game is called and runs, where it lives,
        which launchers know it, and its snapshots."""
        w, lay = self._body()
        lay.setSpacing(SP['2'])
        lay.addWidget(label("Name", "StatLabel"))
        nrow = QHBoxLayout()
        self.ed_name = QLineEdit()
        self.ed_name.textEdited.connect(self._name_edited)
        self.ed_name.returnPressed.connect(self._rename)
        rename = QPushButton("Rename")
        rename.clicked.connect(self._rename)
        nrow.addWidget(self.ed_name, 1)
        nrow.addWidget(rename)
        lay.addLayout(nrow)

        lay.addWidget(label("Executable", "StatLabel"))
        erow = QHBoxLayout()
        self.ed_exe = QLineEdit()
        self.ed_exe.setReadOnly(True)
        change = QPushButton("Change…")
        change.clicked.connect(self._pick_exe)
        erow.addWidget(self.ed_exe, 1)
        erow.addWidget(change)
        lay.addLayout(erow)

        rows = QVBoxLayout()
        rows.setContentsMargins(0, SP['2'], 0, 0)
        rows.setSpacing(SP['2_5'])
        r, self.ov_folder = self._row(rows, "Folder")
        self.btn_copy_folder = icon_button(G['copy'], "Copy folder path", 28, "Ghost")
        self.btn_copy_folder.clicked.connect(lambda: self._copy(self._folder))
        r.addWidget(self.btn_copy_folder, 0, Qt.AlignmentFlag.AlignTop)
        self._folder = ''
        r, self.ov_steam = self._row(rows, "Steam")
        self.btn_steam = QPushButton()
        self.btn_steam.clicked.connect(self._toggle_steam)
        r.addWidget(self.btn_steam)
        r, self.ov_heroic = self._row(rows, "Heroic")
        self.btn_heroic = QPushButton()
        self.btn_heroic.clicked.connect(self._toggle_heroic)
        r.addWidget(self.btn_heroic)
        if not has('heroic'):
            _hide_row(r)
        lay.addLayout(rows)

        # Snapshots (btrfs): undo an update, a Proton change, winetricks.
        self.snap_box = QWidget()
        snl = QVBoxLayout(self.snap_box)
        snl.setContentsMargins(0, SP['2'], 0, 0)
        snl.setSpacing(SP['1_5'])
        self.snap_title = label("Snapshots", "StatLabel")
        snl.addWidget(self.snap_title)
        self.snap_note = label("", "Muted", wrap=True)
        snl.addWidget(self.snap_note)
        self.snap_rows = QVBoxLayout()
        self.snap_rows.setSpacing(SP['1'])
        snl.addLayout(self.snap_rows)
        sbr = QHBoxLayout()
        self.snap_take = QPushButton("Snapshot now")
        self.snap_take.clicked.connect(lambda: self._act('snapshot-now'))
        self.snap_enable = QPushButton("Enable snapshots")
        self.snap_enable.setToolTip("Moves the game into its own btrfs subvolume — instant, "
                                    "and it takes no extra space")
        self.snap_enable.clicked.connect(lambda: self._act('snapshots-enable'))
        sbr.addWidget(self.snap_take)
        sbr.addWidget(self.snap_enable)
        sbr.addStretch()
        snl.addLayout(sbr)
        self.snap_box.setVisible(False)
        lay.addWidget(self.snap_box)
        return w

    def _launch_tab(self):
        """Launch: for a game Nexus launches, the tiles (LaunchPanel, w-183:
        Proton and Start from, suggestions, eight groups of switches), with
        one Apply bar for everything that waits. Steam and Heroic games
        (whose launchers own their options) get only the advice:
        suggestions and protongen's tuning to copy."""
        w, lay = self._body()
        lay.setSpacing(SP['3'])

        self.perf = LaunchPanel()
        self.cb_proton = self.perf.cb_proton
        self.cb_proton.activated.connect(self._proton_picked)
        self.seg_via = self.perf.seg_via
        self.seg_via.changed.connect(self._via_picked)
        self.btn_copy_opts = self.perf.btn_copy_opts
        self.perf.changed.connect(self._perf_edited)
        self.perf.run_now.connect(self._run_now)
        self.perf.follow_wanted.connect(self._follow_base)
        self.perf.protongen_wanted.connect(self._open_protongen)
        self.perf.this_pc_wanted.connect(self._open_this_pc)
        self.perf.copy_wanted.connect(self._copy)
        lay.addWidget(self.perf)

        # A Steam game can follow the base profile (w-242): the switch, or why not.
        self.steam_base = SteamBaseRow()
        self.steam_base.job.connect(lambda args, title, steam: self._emit(args, title, steam))
        self.steam_base.changed.connect(self._sync_launch_section)
        lay.addWidget(self.steam_base)

        # Suggested fixes: recipes for this GPU and game (Add applies one now;
        # for Steam/Heroic games, Copy for their own launch options).
        self.sugg_box = QWidget()
        sl = QVBoxLayout(self.sugg_box)
        sl.setContentsMargins(0, 0, 0, 0)
        sl.setSpacing(SP['1_5'])
        self.tune_sugg_title = label("", "StatLabel")
        sl.addWidget(self.tune_sugg_title)
        self.tune_rows = QVBoxLayout()
        self.tune_rows.setSpacing(SP['1'])
        sl.addLayout(self.tune_rows)
        self.sugg_box.setVisible(False)
        lay.addWidget(self.sugg_box)

        # protongen's saved options for a Steam/Heroic game, to paste there.
        self.tune_pg_row = QWidget()
        tpl = QVBoxLayout(self.tune_pg_row)
        tpl.setContentsMargins(0, 0, 0, 0)
        tpl.setSpacing(SP['1_5'])
        self.tune_pg_title = label("protongen tuning", "StatLabel")
        tpl.addWidget(self.tune_pg_title)
        pgrow = QHBoxLayout()
        self.tune_pg = QLineEdit()
        self.tune_pg.setReadOnly(True)
        pgrow.addWidget(self.tune_pg, 1)
        self.tune_pg_copy = QPushButton("Copy")
        self.tune_pg_copy.setToolTip("Copy, then paste into Steam → Properties → Launch options")
        self.tune_pg_copy.clicked.connect(lambda: self._copy(self.tune_pg.text()))
        pgrow.addWidget(self.tune_pg_copy)
        tpl.addLayout(pgrow)
        self.tune_pg_row.setVisible(False)
        lay.addWidget(self.tune_pg_row)

        # One Apply for Proton, Start from and the tiles: shown only while
        # something differs from what the game uses now.
        self.apply_bar = QFrame()
        self.apply_bar.setObjectName("Card")
        bl = QHBoxLayout(self.apply_bar)
        bl.setContentsMargins(SP['4'], SP['2'], SP['2'], SP['2'])
        bl.setSpacing(SP['2'])
        self.pending_text = label("", "ApplyText")
        bl.addWidget(self.pending_text, 1)
        discard = QPushButton("Discard")
        discard.clicked.connect(self._discard_launch)
        self.btn_apply = QPushButton("Apply")
        self.btn_apply.setObjectName("Primary")
        self.btn_apply.setToolTip("Writes the changes into launch.sh, the Steam shortcut and "
                                  "Heroic")
        self.btn_apply.clicked.connect(self._apply_launch)
        bl.addWidget(discard)
        bl.addWidget(self.btn_apply)
        self.apply_bar.setVisible(False)
        lay.addWidget(self.apply_bar)
        return w

    def _dlc_tab(self) -> QWidget:
        """Manage → DLC (w-249): a store game's DLC, ticked when installed.
        Ticking or unticking waits for Apply, like the Launch section."""
        w, v = self._column(SP['2'])
        self.dlc_state = label("", "Muted", wrap=True)
        v.addWidget(self.dlc_state)
        self.dlc_ticks = TickList("All DLC")
        self.dlc_ticks.changed.connect(self._dlc_pending)
        v.addWidget(self.dlc_ticks)
        self.dlc_bar = QFrame()
        self.dlc_bar.setObjectName("Card")
        bl = QHBoxLayout(self.dlc_bar)
        bl.setContentsMargins(SP['4'], SP['2'], SP['2'], SP['2'])
        bl.setSpacing(SP['2'])
        self.dlc_text = label("", "ApplyText", wrap=True)
        bl.addWidget(self.dlc_text, 1)
        discard = QPushButton("Discard")
        discard.clicked.connect(self._dlc_discard)
        self.dlc_apply = QPushButton("Apply")
        self.dlc_apply.setObjectName("Primary")
        self.dlc_apply.clicked.connect(self._dlc_apply)
        bl.addWidget(discard)
        bl.addWidget(self.dlc_apply)
        self.dlc_bar.setVisible(False)
        v.addWidget(self.dlc_bar)
        self._dlc_rows: list = []
        self._dlc_slug = None
        self._dlc_busy = False
        return w

    def _load_dlc(self, force: bool = False):
        """Ask the CLI which DLC the store has for this game and which are
        installed (it reads the store: a moment)."""
        g = self.game or {}
        spec = g.get('store_spec')
        if not spec or not dlc_wanted(g) or self.sec_dlc.isHidden():
            return
        if not force and self._dlc_slug == g['slug'] and self._dlc_rows:
            return
        slug = g['slug']
        self._dlc_slug, self._dlc_busy = slug, True
        self.dlc_state.setText("Checking what the store has…")
        self.dlc_state.setVisible(True)

        def got(data, err):
            self._dlc_busy = False
            if not alive(self) or (self.game or {}).get('slug') != slug:
                return
            rows = (data or {}).get('dlc') or []
            self._dlc_rows = [r for r in rows if isinstance(r, dict)]
            problem = ((data or {}).get('error') or {}).get('message') if data else (err or '')
            note = ("Offline: showing what is installed." if data and not data.get('checked', True)
                    else problem or '')
            self.dlc_state.setText(note or ("" if self._dlc_rows else "No DLC for this game."))
            self.dlc_state.setVisible(bool(self.dlc_state.text()))
            self.dlc_ticks.set_rows(dlc_manage_rows(self._dlc_rows))
            self._dlc_pending()
        cli_json(['--store-dlc', spec, '--list', '--json'], got, 90000)

    def _dlc_pending(self, *_):
        text = dlc_change_footer(self._dlc_rows, self.dlc_ticks.ticked())
        self.dlc_text.setText(text)
        self.dlc_bar.setVisible(bool(text))

    def _dlc_discard(self):
        self.dlc_ticks.set_rows(dlc_manage_rows(self._dlc_rows))
        self._dlc_pending()

    def _dlc_apply(self):
        g = self.game or {}
        add, drop = dlc_change(self._dlc_rows, self.dlc_ticks.ticked())
        if (add or drop) and g.get('store_spec'):
            self.dlc_bar.setVisible(False)
            self.request.emit(['__dlc__', *dlc_change_args(g['store_spec'], add, drop)], '',
                              False, 'action')
            self._dlc_rows = []                       # read again once the job is done

    def _logs_tab(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, SP['3'], 0, 0)
        row = QHBoxLayout()
        self.cb_log = NoWheelCombo()
        self.cb_log.addItem("Last launch", 'launch_log')
        self.cb_log.addItem("Install log", 'install_log')
        self.cb_log.currentIndexChanged.connect(self._load_log)
        row.addWidget(self.cb_log, 1)
        reload_b = icon_button(G['refresh'], "Reload", 30)
        reload_b.clicked.connect(self._load_log)
        folder = icon_button(G['folder'], "Open logs folder", 30)
        folder.clicked.connect(lambda: self.info.get('install_log') and
                               QDesktopServices.openUrl(QUrl.fromLocalFile(
                                   str(Path(self.info.get('install_log')).parent))))
        row.addWidget(reload_b)
        row.addWidget(folder)
        self.btn_explain = QPushButton("Explain with local AI")
        self.btn_explain.setToolTip("Uses the local model configured in protongen; the log "
                                    "never leaves this machine")
        self.btn_explain.setVisible(False)
        self.btn_explain.clicked.connect(lambda: self._emit(
            ['--explain-log', self.slug], "Explaining the log", False, 'task'))
        row.addWidget(self.btn_explain)
        lay.addLayout(row)
        self.bench_text = label("", "Muted", wrap=True)      # benchmark runs, when any
        self.bench_text.setVisible(False)
        lay.addWidget(self.bench_text)
        self.logview = QPlainTextEdit()
        self.logview.setObjectName("Console")
        self.logview.setReadOnly(True)
        self.logview.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self.logview.setMinimumHeight(220)
        lay.addWidget(self.logview, 1)
        return w

    # ---- data ----
    @property
    def slug(self):
        return self.game.get('slug')

    def show_games(self, games: list[dict]):
        self._build()
        self.games = games
        if len(games) > 1:
            self.batch_title.setText(f"{len(games)} games selected")
            self.batch_names.setText(", ".join(g.get('display_name', g['slug'])
                                               for g in games))
            win = self.window()
            for key, b in self.batch_btns.items():
                b.setVisible((key not in BATCH_NEEDS or has(BATCH_NEEDS[key]))
                             and (not hasattr(win, 'batch_applies')
                                  or win.batch_applies(key, games)))
            self.stack.setCurrentIndex(1)
            return
        self.stack.setCurrentIndex(0)
        same = games and games[0].get('slug') == self.slug
        self.game = games[0] if games else {}
        if not same:
            self.confirm.setVisible(False)
            self.info = {}
            self._store, self._tips = {}, {}
            self._dirty = set()                 # edits belong to the game they were made on
            self._sent = self._was_busy = False
            self.media.set_media([], [])
        # Applied changes wait for their jobs: once the game stops being busy,
        # ask again what it uses now, and let go of the edits.
        busy = bool(self.game.get('busy'))
        done_job = same and self._was_busy and not busy
        self._was_busy = busy
        if done_job and self._sent:
            self._sent = False
            self._dirty -= self.LAUNCH_KEYS
        if not same:
            if self._notes_timer.isActive():        # keep what was typed for the last game
                self._notes_timer.stop()
                self._save_notes()
            self.notes_edit.blockSignals(True)
            self.notes_edit.setPlainText(self.game.get('notes') or '')
            self.notes_edit.blockSignals(False)
            self._notes_for = self.slug
            has_notes = bool((self.game.get('notes') or '').strip())
            self.notes_box.setVisible(has_notes)
            self.notes_link.setVisible(not has_notes)
        self._fill()
        self._refresh_info(force=done_job)
        if not same:
            self._load_tips()
        self.snap_box.setVisible(snapshots_shown(self.game))
        if self.sec_files.is_open and not self.snap_box.isHidden():
            self._load_snapshots(force=not same)
        if not same:
            self.show_tab('overview')           # a new game starts on what it is
            self.scroll.verticalScrollBar().setValue(0)
        elif self.current_tab() == 'achievements':
            self._load_achievements()           # the count may have changed

    def _load_snapshots(self, force: bool = False):
        """The game's snapshots, asked from the CLI (when the section is open;
        again after a job, at most every few seconds)."""
        slug = self.slug
        if not slug:
            return
        if not force and self._snap_at[0] == slug and time.monotonic() - self._snap_at[1] < 3:
            return
        self._snap_at = (slug, time.monotonic())

        def done(data, err, slug=slug):
            if slug != self.slug:
                return
            try:
                self._fill_snapshots(data or {'available': False, 'why': err or "no answer",
                                              'snapshots': []})
            except RuntimeError:
                pass
        cli_json(['--snapshots', slug, '--json'], done, 30000)

    def _fill_snapshots(self, s: dict):
        clear_layout(self.snap_rows)
        snaps = s.get('snapshots') or []
        self.snap_take.setVisible(bool(s.get('available')))
        self.snap_enable.setVisible(bool(s.get('convertible')))
        if not s.get('available'):
            self.snap_note.setText(
                "Enable snapshots to roll back to one of these: what's there now is then kept "
                "as a snapshot too." if snaps and s.get('convertible') else
                f"Not available: {s.get('why')}." if s.get('why') else "")
        elif not snaps:
            self.snap_note.setText("None yet. One is taken before every update, Proton change "
                                   "and winetricks run.")
        else:
            self.snap_note.setText("Roll back puts the game and its prefix (settings, saves) "
                                   "back the way they were. What's there now is kept as a "
                                   "snapshot too.")
        self.snap_title.setText(f"Snapshots · {len(snaps)}" if snaps else "Snapshots")
        for x in snaps:
            row = QHBoxLayout()
            row.setContentsMargins(0, 0, 0, 0)
            when = x['created'].replace('T', ' ')[:16]
            text = label(f"{x['label']}\n{when}", None, wrap=True)
            text.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            row.addWidget(text, 1)
            if s.get('available'):          # else the CLI refuses: nothing could undo it
                back = QPushButton("Roll back")
                back.clicked.connect(lambda _=False, n=x['name']: self._act(f"rollback:{n}"))
                row.addWidget(back)
            rm = icon_button(G['trash'], "Delete this snapshot", 28, "Ghost")
            rm.clicked.connect(lambda _=False, n=x['name']: self._act(f"snapshot-delete:{n}"))
            row.addWidget(rm)
            w = QWidget()
            w.setLayout(row)
            self.snap_rows.addWidget(w)

    def _load_tips(self):
        self.sugg_box.setVisible(False)
        self.tune_pg_row.setVisible(False)
        self.sec_launch.setVisible(self._launch_full)
        self.ac_notice.setVisible(False)
        self.steam_base.clear()
        g = self.game or {}
        if g.get('source') == 'steam' and is_installed(g) and has('launch_profiles') \
                and g.get('appid') is not None:
            self.steam_base.load(g['appid'])
        self._store, self._tips = {}, {}
        self._fill_overview()
        self._sync_tabs()
        if self.slug:
            slug = self.slug

            def got(info, _err, slug=slug):
                if slug == self.slug:
                    try:
                        self._fill_about(info or {})
                    except RuntimeError:
                        pass
            cli_json(['--store-info', slug, '--json'], got, 60000, ttl=600)
        slug = self.slug
        if not slug:
            return

        def done(info, _err, slug=slug):
            if slug != self.slug:
                return
            try:
                self._fill_tips(info or {})
            except RuntimeError:
                pass
        self._tips_query = cli_json(['--game-tips', slug, '--json'], done, 60000, ttl=300)

    def _fill_tips(self, info):
        """--game-tips' answer: suggested fixes and protongen tuning (Manage →
        Launch), ProtonDB / Deck / anti-cheat / PCGamingWiki (Overview's At a
        glance), the play length when the facts have none."""
        g = self.game
        self._tips = info or {}
        external = g.get('source', 'nexus') != 'nexus'
        pg = info.get('protongen')
        show_pg = bool(pg) and external and has('proton')
        self.tune_pg_row.setVisible(show_pg)
        if show_pg:
            self.tune_pg.setText(pg['launch_options'])
            self.tune_pg.setCursorPosition(0)
        clear_layout(self.tune_rows)
        recipes = info.get('recipes', [])
        self.tune_sugg_title.setText(f"Suggestions for {info.get('gpu') or 'your GPU'}"
                                     if recipes else "")
        for i, r in enumerate(recipes):
            row = QHBoxLayout()
            name = plain_label(r['name'])
            name.setToolTip((r.get('symptom') and f"Fixes: {r['symptom']}\n" or '')
                            + r.get('description', '') + "\n\n" + r['launch_options'])
            row.addWidget(name, 1)
            if r.get('kind') == 'fix':
                row.addWidget(label("fix", "Muted"))
            if external:
                b = QPushButton("Copy")
                b.clicked.connect(lambda _=False, t=r['launch_options']: self._copy(t))
            else:
                b = QPushButton("Add")
                b.setToolTip("Adds this to the game's launch options now (Steam, Heroic and "
                             "launch.sh)")
                b.clicked.connect(lambda _=False, n=r['name']: self._emit(
                    ['--apply-recipe', self.slug, n], f"Applying '{n}'",
                    bool(self.game.get('steam'))))
            row.addWidget(b)
            row.setContentsMargins(0, 0, 0, 0)
            w = QWidget()
            w.setLayout(row)
            self.tune_rows.addWidget(w)
            w.setVisible(i < 5)
        if len(recipes) > 5:
            more = QPushButton(f"Show all {len(recipes)} suggestions")
            more.setObjectName("Ghost")

            def expand(_=False, m=more):
                for j in range(self.tune_rows.count()):
                    wid = self.tune_rows.itemAt(j).widget()
                    if wid is not None:
                        wid.setVisible(True)
                m.setVisible(False)
            more.clicked.connect(expand)
            self.tune_rows.addWidget(more)
        self.btn_explain.setVisible(bool(info.get('llm')) and not external)
        warn = anticheat_warning(info)
        self.ac_notice.setText(warn or '')
        self.ac_notice.setVisible(bool(warn))
        sugg = has('proton') and bool(recipes)
        self.sugg_box.setVisible(sugg)
        if not self._launch_full:            # Steam/Heroic: advice only, when there is some
            self._sync_launch_section()
        self._fill_overview()
        self._fill_summary(g)
        self._sync_tabs()

    def _sync_launch_section(self):
        """Steam and Heroic games: Launch shows only while there is something
        in it (suggestions, protongen's line, the base profile row)."""
        if self._launch_full or not self.slug:
            return
        n = len((self._tips or {}).get('recipes') or [])
        self.sec_launch.setVisible(not self.sugg_box.isHidden()
                                   or not self.tune_pg_row.isHidden()
                                   or not self.steam_base.isHidden())
        self.sec_launch.set_summary(f"{n} suggestion{'s' if n != 1 else ''}" if n
                                    else self.steam_base.summary())

    def _save_notes(self):
        if self._notes_for:
            text = self.notes_edit.toPlainText()[:MAX_NOTE]
            if self.game.get('slug') == self._notes_for:
                self.game['notes'] = text
            self.notes_changed.emit(self._notes_for, text)

    def _fill_about(self, info: dict | None = None):
        """--store-info's answer: the description when the facts lack one,
        reviews, screenshots and trailers (Media), similar games."""
        if info is not None:
            self._store = info
        info = self._store or {}
        st = info.get('store') or {}
        self.media.set_media(st.get('screenshots') or [], st.get('trailers') or [],
                             self.game.get('display_name', ''))
        self._fill_overview()
        self._fill_summary(self.game)
        self._sync_tabs()

    @staticmethod
    def _gamedb_line(gd, head: bool = True, hltb: bool = True) -> str:
        """Rich-text Game-db line: wishlist price, or HLTB/progress for owned
        games, or the release countdown. Every value is escaped; only https
        links are made clickable. head=False leaves out the leading
        "Game-db: " and links "open" at the end instead (At a glance)."""
        if not gd:
            return ''
        esc = html.escape
        bits = []
        price = gd.get('price') or {}
        if gd.get('list') == 'wishlist':
            if price:
                p = f"<b>{esc(price.get('currentStr') or '')}</b>"
                if price.get('cutPct'):
                    p += f" −{int(price['cutPct'])}%"
                bits.append(f"On your wishlist: {p}")
                if price.get('preorder'):
                    bits.append("pre-order")
                elif price.get('atHistoricalLow'):
                    bits.append(f"<span style='color:{P['success']}'>all-time low</span>")
                elif price.get('historicalLowStr'):
                    bits.append(f"low {esc(price['historicalLowStr'])}")
                url = gamedb.safe_url((price.get('best') or {}).get('url'))
                if url:
                    bits.append(f"<a href='{esc(url)}' style='color:{P['accent']}'>open deal</a>")
            else:
                bits.append("On your wishlist")
            rel = gd.get('release')
            if rel:
                bits.append(esc(gamedb.release_label(rel)))
        else:
            hl = gd.get('hltb') or {}
            if hl.get('main') and hltb:
                bits.append(f"HLTB {hl['main']:g} h main")
            c = gd.get('completion') or {}
            if c.get('state') == 'in-progress':
                bits.append(f"{int(c.get('fraction', 0) * 100)}% through")
            elif c.get('label'):
                bits.append(esc(c['label']))
        if gd.get('status_label') or gd.get('status'):        # IGDB: Early Access, Beta…
            bits.append(esc(gd.get('status_label') or str(gd['status']).replace('_', ' ')))
        if not bits:
            return ''
        page = gamedb.safe_url(gd.get('url'), gd.get('url', '').rsplit('/game/', 1)[0])
        ago = fmt_ago(gd.get('fetched_at'))
        if not head:
            return " · ".join(bits) + (
                f" · <a href='{esc(page)}' style='color:{P['accent']}'>open</a>" if page else '')
        head = (f"<a href='{esc(page)}' style='color:{P['accent']}'>Game-db</a>"
                if page else "Game-db")
        return f"{head}: " + " · ".join(bits) + (
            f" <span style='color:{P['muted']}'>({ago})</span>" if ago else '')

    def _copy(self, text):
        QApplication.clipboard().setText(text)
        self.toast.emit("Copied — paste it into Steam → Properties → Launch options."
                        if self.game.get('source') == 'steam' else "Copied.", 'success')

    def _emit_menu(self):
        if self.game:
            self.menu.emit(self.game, self.btn_more.mapToGlobal(
                QPoint(0, self.btn_more.height())))

    def keyPressEvent(self, ev):
        if ev.key() == Qt.Key.Key_Menu:                 # X, from anywhere in the panel
            self._emit_menu()
        else:
            super().keyPressEvent(ev)

    # The pills over the hero: only state that matters right now.
    def _pills(self, g: dict) -> list[tuple[str, str | None]]:
        out = [(SOURCE_LABEL.get(g.get('source', 'nexus'), ''), None),
               ("Not installed", 'muted') if not is_installed(g) else ('', None),
               ("Playing now", 'success') if g.get('playing') else ('', None),
               ("Starting…", 'accent') if g.get('launching') and not g.get('playing')
               else ('', None)]
        if g.get('managed_by'):
            out.append((f"Kept up to date by {launcher_name(g['managed_by'])}", None))
        if g.get('repack_online') and not g.get('repack_update'):
            out.append(("Update posted", 'warning'))
        elif g.get('update_pending'):
            out.append(("Update ready", 'warning'))
        if g.get('dup_also'):
            out.append(("Also in " + " & ".join(SOURCE_LABEL.get(x, x)
                                                for x in g['dup_also']), None))
        rel = status_pill(self._context_facts())
        if rel:
            out.append(rel)
        live = [r.get('name') or '' for r in FRIENDS.playing_in(_game_store_id(g))]
        if live:
            out.append((f"{names_text(live)} {'is' if len(live) == 1 else 'are'} playing",
                        'live_on_art'))
        return [(t, r) for t, r in out if t]

    def _sync_pills(self):
        pills = self._pills(self.game)
        if pills != getattr(self, '_pills_shown', None):
            self._pills_shown = pills
            clear_layout(self.chips)
            for text, role in pills:
                lab = plain_label(text, None) if role == 'live_on_art' else label(text, None)
                lab.setStyleSheet(pill_qss(P['glass_hi'], P[role] if role and role != 'muted'
                                           else P['on_art']))
                lab.setFixedHeight(PILL_H)
                self.chips.addWidget(lab)

    def _friends_changed(self):
        """New friends data: the hero pill and the Friends block."""
        if self.__dict__.get('_built') and self.game and len(self.games) <= 1:
            self._sync_pills()
            self.friends_box.set_game(self.game)

    def _fill(self):
        g = self.game
        if not g:
            return
        self.hero.set_game(g)
        self.name.setText(g.get('display_name', g['slug']))
        self.name.setVisible(not self.hero.has_logo())     # the logo already names it
        src = g.get('source', 'nexus')
        self._sync_pills()
        external = src != 'nexus'
        self._launch_full = not external and has('launch_profiles')
        self.perf.setVisible(self._launch_full)
        for sec in (self.sec_files, self.sec_trouble):
            sec.setVisible(not external)
        if self._launch_full:
            self.sec_launch.setVisible(True)
        elif not self.slug or (self.sugg_box.isHidden() and self.tune_pg_row.isHidden()
                               and self.steam_base.isHidden()):
            self.sec_launch.setVisible(False)
        if external:
            self.confirm.setVisible(False)
        self.sec_dlc.setVisible(not external and dlc_wanted(g) and is_installed(g))
        self.sec_dlc.set_summary(dlc_summary(g))
        if not dlc_wanted(g) or g['slug'] != self._dlc_slug:
            self._dlc_rows, self._dlc_slug = [], None
            self.dlc_ticks.set_rows([])
            self.dlc_bar.setVisible(False)
            if dlc_wanted(g) and self.sec_dlc.is_open:
                self._load_dlc(force=True)
        elif self.sec_dlc.is_open and not self._dlc_rows and not self._dlc_busy:
            self._load_dlc(force=True)
        steam = src == 'steam'
        self.steam_tools.setVisible(steam)
        for act in ('steam-props', 'protongen'):
            self.tool_btns[act].setVisible(steam and is_installed(g)
                                           and (act != 'protongen' or has('protongen')))
        self._fill_fav(g)
        self.btn_play.setText(play_label(g))
        self.btn_play.setEnabled(play_enabled(g))
        pulse(self.btn_play, g.get('launching') and not g.get('playing'))     # "Starting…"
        self._fill_summary(g)
        self._fill_overview()
        if self._launch_full:
            self.sec_launch.set_summary(self.perf.summary() or g.get('proton') or '')
        self.sec_files.set_summary(" · ".join(x for x in (
            "Steam" if g.get('steam') else '', "Heroic" if g.get('heroic') else '') if x))
        self.ov_steam.setText("In your Steam library" if g.get('steam') else "Not added")
        self.btn_steam.setText("Remove" if g.get('steam') else "Add")
        self.ov_heroic.setText("In your Heroic library" if g.get('heroic') else "Not added")
        self.btn_heroic.setText("Remove" if g.get('heroic') else "Add")
        exe = g.get('exe')
        self._folder = str(Path(exe).parent) if exe else (g.get('wine_prefix') or '')
        self.ov_folder.setText(soft_wrap(self._folder) or '—')
        self.btn_copy_folder.setVisible(bool(self._folder))
        # A refresh (library reload, a game starting…) must not throw away
        # what's being typed: edited fields keep their text until applied.
        if 'name' not in self._dirty and not self.ed_name.hasFocus():
            self.ed_name.setText(g.get('display_name', ''))
        self.ed_exe.setText(exe or '')
        self._update_pending()
        self._sync_tabs()

    def _context_facts(self) -> dict | None:
        """The game's facts (overview_facts) with what this panel holds."""
        return overview_facts(self.game, self._store, self._tips) or None

    def _fill_overview(self):
        """Overview from what is known now: the context block, the stat
        tiles, More like this; a plain line when nothing is known."""
        rec = self._context_facts() or {}
        st = (self._store or {}).get('store') or {}
        self.context.studio_ok = self.studio_ok
        ctx = self.context.set_facts(rec, st.get('blurb') or '')
        counts = self.studio_counts() if callable(self.studio_counts) else None
        tiles = self.tiles.set_sections(overview_model(
            rec, self._store, self._tips, self.game, linux=has('proton'),
            studio_counts=counts))
        similar = self._fill_similar()
        self.friends_box.set_game(self.game)
        line, tip = dlc_left_out_line((self.game or {}).get('store_dlc_left_out'))
        self.dlc_note.setText(amp(line))
        self.dlc_note.setToolTip(tip)
        self.dlc_note.setVisible(bool(line))
        self.bare_note.setVisible(not (ctx or tiles or similar))

    def _open_studio(self, key: str):
        """A Studio row: the same page the studio chips open, only when it
        has one."""
        if callable(self.studio_ok) and self.studio_ok(key):
            self.filter_library.emit(key)

    # Kept for older callers: the context block now lives in Overview.
    _fill_context = _fill_overview

    def _fill_similar(self) -> bool:
        similar = []
        for s in ((self._store or {}).get('similar') or [])[:6]:
            if s.get('owned_slug'):
                similar.append((f"{s['name']}  · in your library", 'reveal', s['owned_slug']))
            elif str(s.get('url', '')).startswith('https://store.steampowered.com/'):
                similar.append((f"{s['name']}  ↗", 'url', s['url']))
        if similar != getattr(self, '_similar_shown', None):
            self._similar_shown = similar
            clear_layout(self.similar)
            for text, kind, target in similar:
                b = QPushButton(amp(text))
                b.setObjectName("TagChip")
                b.setCursor(Qt.CursorShape.PointingHandCursor)
                if kind == 'reveal':
                    b.setToolTip("Show it in your library")
                    b.clicked.connect(lambda _=False, sl=target: self.reveal.emit(sl))
                else:
                    b.setToolTip("Open its Steam store page")
                    b.clicked.connect(lambda _=False, u=target: QDesktopServices.openUrl(QUrl(u)))
                self.similar.addWidget(b)
        self.similar_box.setVisible(bool(similar))
        return bool(similar)

    def _fill_fav(self, g):
        fav = bool(g.get('favorite'))
        b = self.btn_fav
        if bool(b.property('on')) != fav or not b.toolTip():
            b.setText(G['star'] if fav else G['star_outline'])
            b.setProperty('on', fav)
            b.style().unpolish(b)
            b.style().polish(b)
        b.setToolTip("Remove from favourites" if fav else "Add to favourites")

    def _fill_summary(self, g):
        """The quiet fact line and the progress strip."""
        mins = g.get('playtime_minutes') or 0
        last = g.get('last_played')
        bits = [f"{fmt_hours(mins)} played" if mins else "Never played",
                f"last played {fmt_relative(last)}" if last and fmt_relative(last) else '']
        if is_installed(g):
            bits.append(fmt_size(g.get('disk_bytes')) or '')
        elif g.get('download_bytes'):
            bits.append(f"{fmt_size(g['download_bytes'])} download")
        self.facts_line.setText(" · ".join(b for b in bits if b))
        proton = (self.info.get('proton') if self.info else None) or g.get('proton')
        added = g.get('added_at')
        tier = ((self._tips or {}).get('protondb') or {}).get('tier') or g.get('protondb')
        self.facts_line.setToolTip("\n".join(x for x in (
            f"Last played {last.replace('T', ' ')[:16]}" if last else '',
            f"Installed {fmt_relative(added)}" if added and is_installed(g) else '',
            f"Proton: {proton}" if proton and has('proton') else '',
            f"ProtonDB: {str(tier).capitalize()}" if tier and has('proton') else '') if x))
        length = (self._context_facts() or {}).get('length') or {}
        story = bool(length.get('main')) and mins > 0
        if story:
            _text, note, frac, tip = GameContext.length_line(length, mins)
            self.meter_story.set(note, frac or 0.0, tip)
        self.meter_story.setVisible(story)
        ach = self._ach()
        if ach:
            done, total = ach
            self.meter_ach.set(f"{done} / {total}", done / total,
                               f"{round(100 * done / total)}% of this game's achievements")
            self.meter_ach.value.setStyleSheet(f"color: {P['success']};" if done == total else "")
        self.meter_ach.setVisible(ach is not None)
        deal = self._gamedb_line((self._tips or {}).get('gamedb'), hltb=False)
        self.gamedb_note.setText(deal)
        self.gamedb_note.setVisible(bool(deal))
        self.progress.setVisible(story or ach is not None or bool(deal))

    def _load_achievements(self):
        """The list, from Steam's stats cache via the CLI (or a repack's
        emulator files): only once the tab is opened, and again when the
        count changes."""
        ach = self._ach()
        if not ach:
            return
        g = self.game
        if self._ach_for == (g['slug'], ach[0]):
            return                                  # already listed
        self._ach_for = (g['slug'], ach[0])
        clear_layout(self.ach_rows)
        self.ach_rows.addWidget(label("Loading…", "Muted"))
        slug = g['slug']

        def done(data, err):
            if self.game.get('slug') != slug:
                return
            try:
                self._fill_achievements(data or {}, err)
            except RuntimeError:
                pass
        ident = str(g['appid']) if g.get('source') == 'steam' else g['slug']
        cli_json(['--achievements', ident, '--json'], done, 30000, ttl=120)

    ACH_SHOWN = 60

    def _fill_achievements(self, data, err):
        """Recently unlocked first (newest at the top), then still to get."""
        clear_layout(self.ach_rows)
        items = data.get('items') or []
        if not items:
            self.ach_rows.addWidget(label(err or "Steam hasn't recorded any yet.", "Muted"))
            return
        got = sorted((a for a in items if a.get('unlocked')), key=lambda a: -(a.get('time') or 0))
        todo = [a for a in items if not a.get('unlocked')]
        left = self.ACH_SHOWN
        for title, group in (("Recently unlocked", got), ("Still to get", todo)):
            if not group or left <= 0:
                continue
            if self.ach_rows.count():
                self.ach_rows.addSpacing(SP['2'])
            self.ach_rows.addWidget(kicker(title))
            for a in group[:left]:
                self.ach_rows.addWidget(AchievementRow(a))
            left -= len(group[:left])
        if len(items) > self.ACH_SHOWN:
            self.ach_rows.addWidget(label(f"…and {len(items) - self.ACH_SHOWN} more", "Muted"))

    # Older keys (menus, shortcuts, the five sections before w-54) -> (tab, section).
    SECTION_KEYS = {'launch': ('manage', 'launch'), 'tune': ('manage', 'launch'),
                    'dlc': ('manage', 'dlc'),
                    'files': ('manage', 'files'), 'snapshots': ('manage', 'files'),
                    'troubleshoot': ('manage', 'troubleshoot'), 'log': ('manage', 'troubleshoot'),
                    'about': ('overview', 'about'), 'compat': ('overview', 'tiles'),
                    'achievements': ('achievements', None), 'media': ('media', None),
                    'trailers': ('media', None), 'notes': ('overview', 'notes'),
                    'overview': ('overview', None), 'manage': ('manage', None)}

    def open_section(self, key):
        """Show the tab `key` lives in, and open (and scroll to) its section."""
        tab, part = self.SECTION_KEYS.get(key, (None, None))
        if tab is None or self.tabs.item(tab).isHidden():
            return
        sec = {'launch': self.sec_launch, 'dlc': self.sec_dlc, 'files': self.sec_files,
               'troubleshoot': self.sec_trouble}.get(part)
        if sec is not None and sec.isHidden():
            return
        self.show_tab(tab)
        target = None
        if sec is not None:
            sec.set_open(True)
            target = sec.head
        elif part == 'notes':
            self.notes_link.setVisible(False)
            self.notes_box.setVisible(True)
            self.notes_edit.setFocus(Qt.FocusReason.OtherFocusReason)
            target = self.notes_edit
        elif part == 'tiles' and not self.tiles.isHidden():
            target = next((self.tiles.tile[k] for k in ('linux', 'pc')
                           if not self.tiles.tile[k].isHidden()), self.tiles)
        elif tab != 'overview' or part == 'about':
            target = self.tabs.item(tab)
        if target is not None:
            QTimer.singleShot(0, lambda: alive(target) and focus_and_reveal(target))

    def _refresh_info(self, force: bool = False):
        slug = self.slug
        if not slug or self.game.get('source', 'nexus') != 'nexus':
            return
        # Selection syncs often (every library refresh); one query per game
        # every few seconds is plenty, and again as soon as a job finishes.
        last = getattr(self, '_info_at', (None, 0.0))
        if not force and last[0] == slug and time.monotonic() - last[1] < 5 and self.info:
            return
        self._info_at = (slug, time.monotonic())

        def done(info, err, slug=slug):
            if slug != self.slug:
                return
            try:
                self._apply_info(info or {}, err)
            except RuntimeError:
                pass
        self._info_query = cli_json(['--show-launch', slug, '--json'], done)

    def _apply_info(self, info, err):
        self.info = info
        pinned = info.get('proton_pinned')
        follows = (info.get('base') or {}).get('state') == 'follow'
        first = (f"Base · {info.get('proton')}" if follows and not pinned and info.get('proton')
                 else f"Default ({info.get('proton') if not pinned else 'global'})")
        items = [(first, '')] \
            + [(n, n) for n in info.get('protons', [])]
        choice = self.cb_proton.currentData() if 'proton' in self._dirty else None
        if items != [(self.cb_proton.itemText(i), self.cb_proton.itemData(i))
                     for i in range(self.cb_proton.count())]:
            # Rebuilt only when the list changed: a refresh doesn't close an
            # open popup or drop a pick that hasn't been applied yet.
            self.cb_proton.blockSignals(True)
            self.cb_proton.clear()
            for text, data in items:
                self.cb_proton.addItem(text, data)
            self.cb_proton.blockSignals(False)
        want = choice if choice is not None else (pinned or '')
        self.cb_proton.setCurrentIndex(max(0, self.cb_proton.findData(want)))
        if info.get('exe'):
            self.ed_exe.setText(info['exe'])
        via = info.get('launch_via') or 'nexus'
        self._base = {'proton': pinned or '', 'via': via}
        self.perf.set_info(self.slug, info, keep_edits='perf' in self._dirty)
        if self._launch_full:
            self.sec_launch.set_summary(self.perf.summary() or info.get('proton') or '')
        if 'via' not in self._dirty:
            self.seg_via.set_current(via, animate=False)
        steam_item = self.seg_via.item('steam')
        steam_item.setEnabled(bool(info.get('in_steam')) or via == 'steam')
        if not info.get('in_steam'):
            steam_item.setToolTip("Add the game to Steam first (Game and files → Steam)")
        self.perf.btn_debug.setEnabled(bool(info.get('protongen_installed')))
        pg = info.get('protongen')
        if info.get('protongen_installed') and pg and pg.get('differs'):
            self.pg_notice.setVisible(has('protongen'))
            self.pg_notice_text.setText("protongen has different tuning for this game. Pull it "
                                        "in to use it in Steam, Heroic and launch.sh.")
        else:
            self.pg_notice.setVisible(False)
        if self.sec_trouble.is_open:
            self._load_log()
        if self.game:
            self._fill_summary(self.game)
        self._update_pending()

    def _load_bench(self):
        slug = self.slug
        if not slug or self.game.get('source', 'nexus') != 'nexus':
            self.bench_text.setVisible(False)
            return

        def done(data, _err, slug=slug):
            if slug != self.slug:
                return
            runs = (data or {}).get('runs') or []
            self.bench_text.setText("<b>Benchmarks</b><br>" + "<br>".join(
                f"{html.escape(fmt_relative(r['at']) or r['at'])}: avg {r['avg_fps']:g} fps · "
                f"1% low {r['low_1']:g} · 0.1% low {r['low_01']:g} · {r['seconds']:g} s"
                for r in runs[:3]))
            self.bench_text.setVisible(bool(runs))
        cli_json(['--bench-results', slug, '--json'], done, 30000, ttl=30)

    def _load_log(self):
        self._load_bench()
        path = self.info.get(self.cb_log.currentData())
        if not path:
            self.logview.setPlainText("Nothing logged yet." if self.info else "Loading…")
            return
        try:
            data = Path(path).read_bytes()
        except OSError as e:
            self.logview.setPlainText(f"Couldn't read {path}: {e}")
            return
        if len(data) > 2_000_000:
            data = b"[... earlier output truncated ...]\n" + data[-2_000_000:]
        self.logview.setPlainText(data.decode('utf-8', 'replace'))
        self.logview.moveCursor(self.logview.textCursor().MoveOperation.End)

    # ---- actions ----
    def _emit(self, args, title, needs_steam, kind='task'):
        name = self.game.get('display_name', self.slug)
        self.request.emit(args, f"{title} — {name}", needs_steam, kind)

    def _act(self, name):
        self.request.emit(['__action__', name], '', False, 'action')

    def _toggle_steam(self):
        on = self.game.get('steam')
        self._emit(['--remove-steam' if on else '--steam', self.slug],
                   "Removing from Steam" if on else "Adding to Steam", True)

    def _toggle_heroic(self):
        on = self.game.get('heroic')
        self._emit(['--remove-heroic' if on else '--heroic', self.slug],
                   "Removing from Heroic" if on else "Adding to Heroic", False)

    # The launch settings that wait for Apply (the rest act at once).
    LAUNCH_KEYS = frozenset({'proton', 'perf', 'via'})

    def _name_edited(self, _text):
        self._dirty.add('name')

    def _proton_picked(self, _i):
        self._dirty.add('proton')
        self._update_pending()

    def _perf_edited(self):
        self._dirty.add('perf')
        self._update_pending()

    def _via_picked(self, _key):
        self._dirty.add('via')
        self._update_pending()

    def _pending_ops(self) -> list[tuple[list, str, bool]]:
        """The CLI jobs Apply would run, in order: Proton, Reset to base,
        the tiles that changed (--perf, then --keep-try), where Play starts
        from."""
        if not self.slug or not self.info or not self._launch_full:
            return []
        steam = bool(self.game.get('steam'))
        ops = []
        proton = self.cb_proton.currentData()
        if 'proton' in self._dirty and proton is not None and proton != self._base['proton']:
            ops.append((['--proton', self.slug, proton or 'default'], "Switching Proton", steam))
        if 'perf' in self._dirty:
            ops += self.perf.ops(self.slug, steam)
        via = self.seg_via.current() or 'nexus'
        if 'via' in self._dirty and via != self._base['via']:
            ops.append((['--launch-via', self.slug, via],
                        "Launching through Steam" if via == 'steam' else "Launching from Nexus",
                        False))
        return ops

    def _update_pending(self):
        ops = [] if self._sent else self._pending_ops()
        n = sum(1 for args, _t, _s in ops if args[0] in ('--proton', '--launch-via'))
        if 'perf' in self._dirty:
            n += self.perf.count()
        self.pending_text.setText(f"{n} change{'s' if n != 1 else ''} not applied yet")
        self.apply_bar.setVisible(bool(ops))

    def _apply_launch(self):
        ops = self._pending_ops()
        if not ops or self._sent:
            return
        self._send_ops(ops)

    def _send_ops(self, ops):
        # The jobs run one after another, in this order. The edits stay on
        # screen until the game's jobs are done and its settings are read again.
        self._sent = True
        self._update_pending()
        for args, title, steam in ops:
            self._emit(args, title, steam)

    def _discard_launch(self):
        self._dirty -= self.LAUNCH_KEYS
        self._sent = False
        self.perf.discard()
        if self.info:
            self._apply_info(self.info, None)
        else:
            self._update_pending()

    def _rename(self):
        name = self.ed_name.text().strip()
        self._dirty.discard('name')
        if name and name != self.game.get('display_name'):
            self._emit(['--rename', self.slug, name], "Renaming", bool(self.game.get('steam')))

    def _pick_exe(self):
        start = self.ed_exe.text() or self.game.get('wine_prefix') or str(HOME)
        path, _ = QFileDialog.getOpenFileName(
            self, "Choose the game executable",
            str(Path(start).parent if start.endswith('.exe') else start),
            "Windows executables (*.exe)")
        if path:
            self._emit(['--set-exe', self.slug, path], "Changing executable",
                       bool(self.game.get('steam')))

    def _pull_protongen(self):
        self._emit(['--from-protongen', self.slug], "Pulling protongen tuning",
                   bool(self.game.get('steam')))

    def _follow_base(self):
        """"Use my base profile". A plain game's options are Steam's and
        Heroic's own: following the base replaces them, so ask first."""
        if (self.info.get('base') or {}).get('state') == 'plain':
            ask(self, "Use your base profile?",
                "Steam and Heroic keep their own launch options for this game now. Following "
                "your base profile replaces them with it.", "Use my base profile",
                self._do_follow_base, danger=False)
        else:
            self._do_follow_base()

    def _do_follow_base(self):
        self._act('follow-base')

    def _run_now(self, args: list, title: str):
        """A launch job that doesn't wait for Apply (a whole line, the base
        profile): the Launch panel asked first."""
        self._emit(args, title, bool(self.game.get('steam')) and args[0] != '--base-edit')

    def back_sub(self) -> bool:
        """B / Escape on the game page: a Launch sub-page closes first."""
        return self.perf.back()

    def _open_this_pc(self):
        win = self.window()
        if hasattr(win, '_open_settings'):
            win._open_settings('base' if has('launch_profiles') else 'playing')

    def _open_protongen(self):
        self._act('protongen')

    def ask_uninstall(self):
        name = self.game.get('display_name', self.slug)
        kept = self.game.get('managed_by')
        self.confirm_text.setText(
            f"Remove {name} from Nexus? {launcher_name(kept)} keeps the game and its files; "
            f"this takes it out of Steam and the app menu, and Nexus won't add it again."
            if kept else
            f"Uninstall {name}? This deletes its install folder and removes it from Steam, "
            f"Heroic and the app menu. Logs are kept.")
        self.confirm_snaps.setChecked(False)
        self.confirm_snaps.hide()
        if not self.snap_box.isHidden():
            def done(data, _err, slug=self.slug):
                n = len((data or {}).get('snapshots') or [])
                if slug == self.slug and n and alive(self.confirm_snaps):
                    self.confirm_snaps.setText(
                        f"Also delete its {n} snapshot{'s' if n > 1 else ''} "
                        f"(they hold copies of its saves)")
                    self.confirm_snaps.show()
            cli_json(['--snapshots', self.slug, '--json'], done, 30000)
        self.confirm.setVisible(True)
        page = self.stack.currentWidget()
        if isinstance(page, QScrollArea):
            QTimer.singleShot(0, lambda: alive(page, self.confirm)
                              and page.ensureWidgetVisible(self.confirm))

    def _do_uninstall(self):
        self.confirm.setVisible(False)
        args = ['--uninstall', self.slug, '--yes']
        if has('save_backup') and self.confirm_backup.isChecked():
            args.append('--save-backup')
        if not self.confirm_snaps.isHidden() and self.confirm_snaps.isChecked():
            args.append('--remove-snapshots')
        self._emit(args, "Uninstalling", bool(self.game.get('steam')))



def snapshots_shown(game: dict) -> bool:
    """Whether a game has a Snapshots section (and uninstall offers to
    delete its snapshots): a repack in a folder Nexus owns, on btrfs."""
    return has('btrfs') and game.get('source', 'nexus') == 'nexus' \
        and bool(game.get('owned_dir'))


def _hide_row(row):
    """Hide every widget in one of DetailsPanel._row's rows."""
    for i in range(row.count()):
        if (w := row.itemAt(i).widget()) is not None:
            w.hide()


# Siblings, imported last: they import this module too, and every use
# below is inside a function, so the cycle resolves at call time.
from .app import main  # noqa: E402
from .art import (ART, art_source, fit_image, HERO_KINDS, LOGO_KINDS, placeholder_pixmap,
    rounded_pixmap)  # noqa: E402
from .dashboard import _game_store_id, ClickRow  # noqa: E402
from .dlc import (change as dlc_change, change_args as dlc_change_args,  # noqa: E402
                  change_footer as dlc_change_footer, manage_rows as dlc_manage_rows)
from .friends import FRIENDS, FriendsBlock, names_text  # noqa: E402
from .gameinfo import (anticheat_warning, dlc_left_out_line, dlc_summary, dlc_wanted,  # noqa: E402
    is_installed, play_enabled, play_label, SOURCE_LABEL)  # noqa: E402
from .input import focus_and_reveal  # noqa: E402
from .jobs import cli_json, in_thread  # noqa: E402
from .baseprofile import SteamBaseRow  # noqa: E402
from .launchpanel import LaunchPanel  # noqa: E402
from .overview import (_FACTS, credits_text, game_facts, overview_facts, overview_model,
    studio_credits,
    OverviewTiles)  # noqa: E402,F401  (_FACTS, game_facts: tests patch them here)
from .widgets import (amp, ask, clear_layout, FlowLayout, icon_button, icon_label, label, TickList,
    NoWheelCombo, plain_label, SegmentedControl, set_glyph_icon,
    soft_wrap)  # noqa: E402
