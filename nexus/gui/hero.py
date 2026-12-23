"""The full-bleed game banner: HeroCarousel (Home) and FollowHero (Theatre, the
Stage), which shows the game that has focus once it has rested there (Dwell)."""

import time
from pathlib import Path

from PyQt6.QtCore import (pyqtSignal, QEasingCurve, QObject, QPoint, QRectF, QSize, Qt, QTimer,
    QVariantAnimation)
from PyQt6.QtGui import (QBrush, QColor, QImage, QImageReader, QLinearGradient, QPainter,
    QPainterPath, QPixmap)
from PyQt6.QtWidgets import QApplication, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from ..features import has
from . import motion
from .fmt import fmt_hours, fmt_relative, fmt_size
from .theme import FS, G, GRAD, MS, P, pill_qss, R, SP, STAGE_BTN_H
from .ticket import TicketButton


class HeroCarousel(QWidget):
    """The cinematic banner on Home: up to five featured games, full-bleed
    art with the game's logo, a few facts, and Play. It cross-fades to the
    next game every few seconds — never while you're pointing at it, while
    it has focus, while it's hidden or while the window is in the
    background. Portrait-only art gets a blurred backdrop with the cover
    inset, so even repacks without a hero image look intentional."""
    play = pyqtSignal(dict)
    open = pyqtSignal(dict)
    menu = pyqtSignal(dict, QPoint)
    tint = pyqtSignal(object)            # QColor of the current art

    INTERVAL = 8000

    def __init__(self, scale: float = 1.0):
        super().__init__()
        self.scale = scale
        self.games: list[dict] = []
        self.i = 0
        self._frames: dict[tuple, QPixmap] = {}
        self._sources: dict[tuple, QImage] = {}   # decoded art, a little over banner size
        self._logos: dict[tuple, QPixmap] = {}
        # While the window is being resized the old frame is stretched; the
        # art is rebuilt once, when the size settles.
        self._settle = QTimer(self)
        self._settle.setSingleShot(True)
        self._settle.setInterval(120)
        self._settle.timeout.connect(self._settled)
        self._cur = self._prev = None          # (path, is_portrait)
        self._fade = 1.0
        self.setMinimumHeight(int(300 * scale))
        self._anim = QVariantAnimation(self)
        self._anim.setStartValue(0.0)
        self._anim.setEndValue(1.0)
        self._anim.setEasingCurve(QEasingCurve.Type.InOutQuad)
        self._anim.valueChanged.connect(self._faded)
        self.timer = QTimer(self)
        self.timer.setInterval(self.INTERVAL)
        self.timer.timeout.connect(self._auto)

        lay = QVBoxLayout(self)
        m = int(SP['8'] * 1.5 * scale)
        lay.setContentsMargins(m, m, m, int(SP['6'] * scale))
        lay.setSpacing(int(SP['2'] * scale))
        lay.addStretch()
        self.kicker = label("", "HeroKicker")
        lay.addWidget(self.kicker)
        self.logo = QLabel()
        self.logo.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        lay.addWidget(self.logo)
        self.title = label("", "HeroTitle", wrap=True)
        self.title.setStyleSheet(f"font-size: {int(36 * scale)}px;")
        self.title.setMaximumWidth(int(640 * scale))
        lay.addWidget(self.title)
        self.facts = QHBoxLayout()
        self.facts.setSpacing(SP['1_5'])
        lay.addLayout(self.facts)
        lay.addSpacing(int(SP['2'] * scale))
        # The Play row; the Stage adds For you now's pill at its end (w-89).
        row = self.actions = QHBoxLayout()
        row.setSpacing(SP['2'])
        btn_h = int(STAGE_BTN_H * scale)
        self.btn = TicketButton("Play", game=lambda: self.game)
        set_glyph_icon(self.btn, G['play'], int(20 * scale), 'on_accent', hover_role=None)
        self.btn.setMinimumSize(int(150 * scale), btn_h)
        self.btn.clicked.connect(lambda: self.play.emit(self.game))
        self.btn_details = QPushButton("Details")
        self.btn_details.setObjectName("Glass")
        self.btn_details.setMinimumHeight(btn_h)
        self.btn_details.clicked.connect(lambda: self.open.emit(self.game))
        self.btn_more = icon_button(G['more'], "More actions", btn_h, "GlassIcon")
        self.btn_more.clicked.connect(lambda: self.menu.emit(
            self.game, self.btn_more.mapToGlobal(QPoint(0, self.btn_more.height()))))
        row.addWidget(self.btn)
        row.addWidget(self.btn_details)
        row.addWidget(self.btn_more)
        row.addStretch()
        self.btn_prev = icon_button(G['chevron_left'], "Previous", int(36 * scale), "GlassIcon")
        self.btn_next = icon_button(G['chevron_right'], "Next", int(36 * scale), "GlassIcon")
        self.btn_prev.clicked.connect(lambda: self.step(-1))
        self.btn_next.clicked.connect(lambda: self.step(1))
        self.dots = QWidget()
        self.dots.setFixedSize(1, int(36 * scale))
        self.dots.paintEvent = self._paint_dots
        self.dots.mousePressEvent = self._dot_clicked
        row.addWidget(self.btn_prev)
        row.addWidget(self.dots)
        row.addWidget(self.btn_next)
        lay.addLayout(row)

    @property
    def game(self) -> dict:
        return self.games[self.i] if self.games else {}

    # ---- data ----
    def set_games(self, games: list[dict]):
        keep = self.game.get('slug')
        self.games = games[:5]
        slugs = [g['slug'] for g in self.games]
        self.i = slugs.index(keep) if keep in slugs else 0
        many = len(self.games) > 1
        for w in (self.btn_prev, self.btn_next, self.dots):
            w.setVisible(many)
        self.dots.setFixedWidth(max(1, len(self.games) * 16))
        if self.games:
            self._show(animate=False)
        if many and motion.on():
            self.timer.start()
        else:
            self.timer.stop()

    def step(self, d: int):
        if len(self.games) > 1:
            self.i = (self.i + d) % len(self.games)
            self._show(animate=True)
            self.timer.start()              # a manual step restarts the clock

    def wheelEvent(self, ev):
        # A sideways swipe (touchpad, tilt wheel) flips through the games; an
        # up/down wheel keeps scrolling the page.
        dx, dy = ev.angleDelta().x(), ev.angleDelta().y()
        if abs(dx) > abs(dy) and dx:
            now = time.monotonic()
            if now - getattr(self, '_swiped', 0.0) > 0.45:    # one step per gesture
                self._swiped = now
                self.step(-1 if dx > 0 else 1)
            ev.accept()
        else:
            ev.ignore()

    def _auto(self):
        f = QApplication.focusWidget()
        if not self.isVisible() or (self.underMouse() and input_mode() == 'mouse') \
                or (f and self.isAncestorOf(f)) \
                or not self.window().isActiveWindow():
            return
        self.step(1)

    def _show(self, animate: bool):
        g = self.game
        playing = bool(g.get('playing'))
        self.kicker.setText(("Now playing" if playing else
                             "Starting…" if g.get('launching') else
                             "Continue playing" if g.get('last_played') else
                             "Ready to play").upper())
        self.kicker.setProperty('live', playing)
        self.kicker.style().unpolish(self.kicker)
        self.kicker.style().polish(self.kicker)
        self.btn.setText(play_label(g))
        self.btn.setEnabled(play_enabled(g))
        logo, url = art_source(g, LOGO_KINDS)
        pm = self._logo(logo) if logo else QPixmap()
        if not pm.isNull():
            self.logo.setPixmap(pm)
        elif url:
            ART.fetch(url, lambda _p, slug=g.get('slug'): self._arrived(slug))
        self.logo.setVisible(not pm.isNull())
        self.title.setText(g.get('display_name', ''))
        self.title.setVisible(pm.isNull())
        self._fill_facts(g)
        path, url = art_source(g, HERO_KINDS)
        if not path and url:
            ART.fetch(url, lambda _p, slug=g.get('slug'): self._arrived(slug))
        nxt = (path, self._is_portrait(path)) if path else None
        if animate and self._cur is not None and motion.on():
            self._prev, self._cur, self._fade = self._cur, nxt, 0.0
            self._anim.stop()
            self._anim.setDuration(anim_ms(MS['hero']))
            self._anim.start()
        else:
            self._prev, self._cur, self._fade = None, nxt, 1.0
        self.tint.emit(self._tint(path))
        self.dots.update()
        self.update()

    def _fill_facts(self, g: dict):
        """The pills under the logo (Theatre's spotlight shows one line)."""
        last = fmt_relative(g.get('last_played'))
        clear_layout(self.facts)
        tier = g.get('protondb') if has('proton') else None
        facts = [(SOURCE_LABEL.get(g.get('source', 'nexus'), ''), None),
                 (f"Played {last}" if last else '', None),
                 (fmt_hours(g.get('playtime_minutes')) or '', None),
                 (tier.capitalize() if tier in TIER_COLORS else '', TIER_COLORS.get(tier)),
                 (fmt_size(g.get('disk_bytes')) or '', None),
                 ("Update ready" if g.get('update_pending') else '', P['warning'])]
        for text, color in facts:
            if text:
                self.facts.addWidget(self._fact(text, color))
        self.facts.addStretch()

    def _fact(self, text: str, color: str | None) -> QLabel:
        """One fact pill: on glass, `color` or on_art."""
        h = int(24 * self.scale)
        lab = label(text, None)
        lab.setStyleSheet(pill_qss(P['glass'], color or P['on_art'], h, int(10 * self.scale))
                          + f" font-size: {int(FS['xs'] * self.scale)}px;")
        lab.setFixedHeight(h)
        return lab

    def _tint(self, path):
        """The colour the window's background takes from the art."""
        return dominant_color(path)

    def _arrived(self, slug):
        try:
            if self.game.get('slug') == slug:
                self._show(animate=False)
        except RuntimeError:
            pass

    def _faded(self, v):
        self._fade = float(v)
        if self._fade >= 1.0:
            self._prev = None
        self.update()

    @staticmethod
    def _is_portrait(path) -> bool:
        size = QImageReader(path).size()
        return size.isValid() and size.height() > size.width()

    def _logo(self, path) -> QPixmap:
        """The game's logo at banner size, scaled once per file."""
        return scaled_logo(self._logos, path, int(420 * self.scale), int(140 * self.scale))

    def _source(self, path, mtime, w, h) -> QImage | None:
        """The art decoded to cover w x h (with headroom, so a slightly larger
        window doesn't decode again) — a 4K hero image is decoded once, not
        at every size."""
        key = (path, mtime)
        img = self._sources.get(key)
        if img is not None and img.width() >= w and img.height() >= h:
            return img
        reader = QImageReader(path)
        reader.setAutoTransform(True)
        size = reader.size()
        if size.isValid():
            k = min(1.0, max(w / size.width(), h / size.height()) * 1.5)
            if k < 1.0:
                reader.setScaledSize(QSize(max(1, round(size.width() * k)),
                                           max(1, round(size.height() * k))))
        img = reader.read()
        if img.isNull():
            return None
        if len(self._sources) >= 6:
            self._sources.pop(next(iter(self._sources)))
        self._sources[key] = img
        return img

    # ---- paint ----
    def _frame(self, src, size: tuple[int, int] | None = None) -> QPixmap | None:
        """The art scaled to fill this banner, or `size` (Theatre paints the
        spotlight's art full screen); cached per size."""
        if src is None:
            return None
        path, portrait = src
        try:
            mtime = Path(path).stat().st_mtime
        except OSError:
            return None
        w, h = size or (self.width(), self.height())
        key = (path, mtime, w, h)
        if key in self._frames:
            return self._frames[key]
        if self._settle.isActive():          # mid-resize: stretch the last frame
            old = next((f for k, f in reversed(self._frames.items()) if k[:2] == key[:2]),
                       None)
            if old is not None:
                return old.scaled(w, h, Qt.AspectRatioMode.IgnoreAspectRatio,
                                  Qt.TransformationMode.FastTransformation)
        img = self._source(path, mtime, w, h)
        if img is None:
            return None
        pm = QPixmap.fromImage(img)
        out = QPixmap(w, h)
        out.fill(QColor(P['bg']))
        pt = QPainter(out)
        pt.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        pt.setRenderHint(QPainter.RenderHint.Antialiasing)
        if portrait:
            # Blurred, darkened backdrop from the cover itself, cover inset right.
            tiny = pm.scaled(24, 36, Qt.AspectRatioMode.IgnoreAspectRatio,
                             Qt.TransformationMode.SmoothTransformation)
            blur = tiny.scaled(w, h, Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                               Qt.TransformationMode.SmoothTransformation)
            pt.drawPixmap((w - blur.width()) // 2, (h - blur.height()) // 2, blur)
            pt.fillRect(out.rect(), QColor(0, 0, 0, 90))
            ch = int(h * 0.82)
            cw = int(ch * 2 / 3)
            cover = rounded_pixmap(cover_pixmap(path, cw, ch), R['tile'])
            pt.drawPixmap(int(w - cw - w * 0.08), (h - ch) // 2, cover)
        else:
            s = pm.scaled(w, h, Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                          Qt.TransformationMode.SmoothTransformation)
            # Hero art keeps the top (logos / faces) — crop from the upper third.
            pt.drawPixmap((w - s.width()) // 2, -(s.height() - h) // 3, s)
        pt.end()
        if len(self._frames) > 12:
            self._frames.clear()
        self._frames[key] = out
        return out

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        self._settle.start()

    def _settled(self):
        w, h = self.width(), self.height()
        self._frames = {k: f for k, f in self._frames.items() if k[2:] == (w, h)}
        self.update()

    def paintEvent(self, ev):
        pt = QPainter(self)
        pt.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect())
        clip = QPainterPath()
        clip.addRoundedRect(r, R['panel'], R['panel'])
        pt.setClipPath(clip)
        pt.fillRect(r, QColor(P['surface_1']))
        prev, cur = self._frame(self._prev), self._frame(self._cur)
        if prev is not None and self._fade < 1.0:
            pt.drawPixmap(0, 0, prev)
        if cur is not None:
            pt.setOpacity(self._fade if prev is not None else 1.0)
            pt.drawPixmap(0, 0, cur)
            pt.setOpacity(1.0)
        elif prev is None:
            pt.drawPixmap(0, 0, placeholder_pixmap(self.game.get('display_name', ''),
                                                   self.width(), self.height()))
        base = QColor(P['scrim'])       # the page on dark themes; dark under text on light
        # Left scrim for the text, bottom scrim melting into the page.
        g = QLinearGradient(0.0, 0.0, r.width(), 0.0)
        c = QColor(base); c.setAlphaF(0.86); g.setColorAt(0.0, c)
        c = QColor(base); c.setAlphaF(0.45); g.setColorAt(0.38, c)
        c = QColor(base); c.setAlphaF(0.0); g.setColorAt(0.72, c)
        pt.fillRect(r, QBrush(g))
        g = QLinearGradient(0.0, r.bottom(), 0.0, r.top())
        c = QColor(base); c.setAlphaF(0.92); g.setColorAt(0.0, c)
        c = QColor(base); c.setAlphaF(0.0); g.setColorAt(0.5, c)
        pt.fillRect(r, QBrush(g))
        # A whisper of the dusk gradient along the top edge.
        g = QLinearGradient(0.0, 0.0, r.width(), 0.0)
        a, b = (QColor(x) for x in GRAD['dusk'])
        a.setAlphaF(0.0); b.setAlphaF(0.35)
        g.setColorAt(0.0, a); g.setColorAt(1.0, b)
        pt.fillRect(QRectF(0, 0, r.width(), 2), QBrush(g))
        pt.end()

    def _paint_dots(self, ev):
        pt = QPainter(self.dots)
        pt.setRenderHint(QPainter.RenderHint.Antialiasing)
        pt.setPen(Qt.PenStyle.NoPen)
        cy = self.dots.height() / 2
        for i in range(len(self.games)):
            on = i == self.i
            c = QColor(P['on_art']); c.setAlphaF(0.95 if on else 0.35)
            pt.setBrush(c)
            w = 12.0 if on else 6.0
            pt.drawRoundedRect(QRectF(i * 16 + (16 - w) / 2, cy - 3, w, 6.0), 3.0, 3.0)
        pt.end()

    def _dot_clicked(self, ev):
        i = int(ev.position().x() // 16)
        if 0 <= i < len(self.games) and i != self.i:
            self.i = i
            self._show(animate=True)
            self.timer.start()


class Dwell(QObject):
    """Act on a value once it has rested for a while: focus moving along a
    row (or a mouse resting on a tile) only counts where it stops, so
    holding the D-pad doesn't strobe the stage or a tint. `push(value)`
    restarts the wait; `settle(value)` runs when it ends. With Motion off
    (read at push time) it settles at once."""

    def __init__(self, ms: int, settle, parent=None):
        super().__init__(parent)
        self.ms = ms
        self.settle = settle
        self.value = None
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self._fire)

    def push(self, value, ms: int | None = None):
        self.value = value
        wait = anim_ms(self.ms if ms is None else ms)
        if wait:
            self.timer.start(wait)
        else:
            self.timer.stop()
            self._fire()

    def cancel(self):
        self.timer.stop()
        self.value = None

    def _fire(self):
        self.settle(self.value)


class FollowHero(HeroCarousel):
    """A hero that shows one game and moves only when told (`show_game`):
    no timer, no arrows or dots, no swipes. A running or starting game is
    pinned and stays until it ends. Theatre's spotlight and the desk Home's
    Stage build on it."""

    def __init__(self, scale: float = 1.0):
        super().__init__(scale=scale)
        self.timer.stop()
        self.pinned: dict | None = None          # the running game, while there is one
        for w in (self.btn_prev, self.btn_next, self.dots):
            w.hide()
            w.setFocusPolicy(Qt.FocusPolicy.NoFocus)

    def set_games(self, games: list[dict]):
        """The game to show first: the one running or starting (pinned),
        else the fresh copy of the one shown, if it's still there; `show_game`
        moves it from then on, unless one is pinned."""
        self.pinned = now_playing(games)
        keep = self.game.get('slug')
        cur = self.pinned or next((g for g in games if g.get('slug') == keep), None) or \
            (games[0] if games else None)
        moved = cur is not None and cur.get('slug') != keep and self._cur is not None
        self.games, self.i = ([cur] if cur else []), 0
        if self.games:
            self._show(animate=moved)

    def show_game(self, g: dict):
        if self.pinned is not None:
            return                               # the running game stays
        if g.get('slug') != self.game.get('slug'):
            self.games, self.i = [g], 0
            self._show(animate=True)

    def is_pinned(self) -> bool:
        return self.pinned is not None and self.pinned.get('slug') == self.game.get('slug')

    def step(self, d: int):
        pass                                     # no rotation

    def wheelEvent(self, ev):
        ev.ignore()


# Siblings, imported last: they import this module too, and every use
# below is inside a function, so the cycle resolves at call time.
from .art import (anim_ms, ART, art_source, cover_pixmap, dominant_color, HERO_KINDS,  # noqa: E402
    LOGO_KINDS, placeholder_pixmap, rounded_pixmap, scaled_logo)
from .gameinfo import now_playing, play_enabled, play_label, SOURCE_LABEL, TIER_COLORS  # noqa: E402
from .input import input_mode  # noqa: E402
from .widgets import clear_layout, icon_button, label, set_glyph_icon  # noqa: E402
