"""Home's Stage: the game in front, over its art."""

import html
import math

from PyQt6.QtCore import pyqtSignal, QEvent, QRectF, Qt, QTimer
from PyQt6.QtGui import QBrush, QColor, QLinearGradient, QPainter, QPainterPath, QPen
from PyQt6.QtWidgets import QApplication, QLabel, QWidget

from nexus.picks import pick_kicker, VIBE_LABELS

from .common import alive
from .hero import Dwell, FollowHero
from .theme import G, GRAD, P, R, scaled, SP, STAGE_FACT_H
from .dash_base import _visible_games, DASH_DENSITY, DashWidget
from .home_layout import DASH_SIZES, stage_height, stage_pin


class StageArt(FollowHero):
    """The Stage's art (w-85): one game's art, its logo, facts and Play,
    moved only by the Continue row (focus, or the mouse resting on a tile).
    A running or starting game is pinned with "Now playing". Its size sets
    the logo's height; Banner has no fact pills. Its background (w-90) is the
    game's art, the accent gradient or Plain (the `bgmode` property: art,
    gradient, surface); off the art the ink follows (theme.py) and the title
    shows in words instead of the logo."""
    LOGO_H = {'cinematic': 96, 'wide': 96, 'banner': 80}

    def __init__(self):
        super().__init__()
        self.setObjectName("StageArt")
        self.setProperty('bgmode', 'art')
        self.setMinimumHeight(0)
        # Cinematic holds the Continue row too: less air above, so it all
        # fits the 480 px floor (stage_height) without squeezing the row.
        m = self.layout().contentsMargins()
        self.layout().setContentsMargins(m.left(), SP['5'], m.right(), SP['5'])
        self.size_ = 'cinematic'
        self.pin_slug: str | None = None         # Pinned art's game (its kicker says so)
        self.pick_slug: str | None = None        # Pick for me's game (w-91) and its kicker
        self.pick_text = ''
        self.kicker.setTextFormat(Qt.TextFormat.RichText)   # live_kicker's &nbsp;

    def set_size(self, size: str):
        if size == self.size_:
            return
        self.size_ = size
        if self.games:
            self._show(animate=False)

    def on_art(self) -> bool:
        return self.property('bgmode') == 'art'

    def set_bg(self, bg: str):
        """Game art and Pinned art paint the art; 'gradient' and 'surface'
        paint a fill. The ink is in the stylesheet (#StageArt[bgmode=…]): an
        ancestor property, so every child is polished again (w-55)."""
        mode = bg if bg in ('gradient', 'surface') else 'art'
        if self.property('bgmode') == mode:
            return
        self.setProperty('bgmode', mode)
        for w in (self, *self.findChildren(QWidget)):
            w.style().unpolish(w)
            w.style().polish(w)
        set_glyph_icon(self.btn, G['play'], int(20 * self.scale),
                       'accent' if mode == 'gradient' else 'on_accent', hover_role=None)
        if self.games:
            self._show(animate=False)
        self.update()

    def _show(self, animate: bool):
        g = self.game
        # Disabling the focused Play (its game just started) would throw focus
        # somewhere else on the page: Details takes it first.
        if self.btn.hasFocus() and not play_enabled(g):
            self.btn_details.setFocus(Qt.FocusReason.OtherFocusReason)
        super()._show(animate)
        if self.is_pinned():
            self.kicker.setText(live_kicker(g))
        elif self.pick_slug and g.get('slug') == self.pick_slug:
            self.kicker.setText(html.escape(self.pick_text))     # rich text: a title may hold <
        elif self.pin_slug and g.get('slug') == self.pin_slug:
            self.kicker.setText(f"PINNED  ·  {self.kicker.text()}")
        if not self.on_art():
            # A logo is drawn for art (white, mostly): on a light Plain it
            # would vanish, so off the art the title shows in words.
            self.logo.setVisible(False)
            self.title.setVisible(True)

    def _tint(self, path):
        return super()._tint(path) if self.on_art() else None

    def tick(self):
        """The minute changed: "NOW PLAYING · 42 MIN" moves on."""
        if self.is_pinned():
            self.kicker.setText(live_kicker(self.game))

    def _fill_facts(self, g: dict):
        if self.size_ == 'banner':
            clear_layout(self.facts)
            return
        super()._fill_facts(g)

    def _fact(self, text: str, color: str | None) -> QLabel:
        """A QLabel#StageFact: its colours follow the background (theme.py);
        a coloured fact (ProtonDB tier, Update ready) sets only its text colour."""
        lab = label(text, "StageFact")
        if color:
            lab.setStyleSheet(f"color: {color};")
        lab.setFixedHeight(scaled(STAGE_FACT_H))
        return lab

    def _logo(self, path):
        h = self.LOGO_H.get(self.size_, 96)
        return scaled_logo(self._logos, path, h * 3, h)

    # Vespers (w-238), still: a pane struck in its top-right corner (the
    # light crack in bone, about 20 %, fading out toward the middle) when the
    # event cracks glass; a drip edge along the art half of the top edge when
    # it drips (the bundled drip-edge mask, goo's drips until it lands). Both
    # are fixed-size tiles placed by their edge, sizes stepped by
    # PIECE_STEP, so resizing the window doesn't draw a new Stage-sized tile
    # each paint.
    PANE = ('crack-light', 0.18, 0.33, 0.8)           # mask, strength, side (share of w), fade
    PIECE_STEP = 64                                   # tile sizes snap to this (logical px)
    DRIP_EDGE_H = 44
    DRIP_RAMP = (0.45, 0.72)                          # clear over the text, full on the art

    def _step(self, v: float, up: bool = False) -> int:
        """`v` snapped to PIECE_STEP: the nearest step, or the next one up."""
        k = self.PIECE_STEP
        return max(k, int(math.ceil(v / k) if up else round(v / k)) * k)

    def _paint_pieces(self):
        """The Vespers pieces over the art (PANE, the drip edge)."""
        from . import effects
        from .theme import event_piece
        crack, drip = event_piece('cover_screen', 'crack'), event_piece('play_style', 'drip')
        w, h = self.width(), self.height()
        if not (crack or drip) or w <= 0 or h <= 0:
            return
        dpr = max(1.0, self.devicePixelRatioF())
        pt = QPainter(self)
        clip = QPainterPath()
        clip.addRoundedRect(QRectF(self.rect()), R['panel'], R['panel'])
        pt.setClipPath(clip)
        if crack:
            name, alpha, share, fade = self.PANE
            side = self._step(w * share)
            # The impact on the tile's top-right corner, the mask twice the
            # tile across so its lower-left quarter fills it, faded out
            # before the tile's far edges (a corner, not a square).
            img = effects.mask_tile(name, side, side, P['text'], alpha=alpha, anchor='top-right',
                                    share=2.0, fade_to=side * fade, dpr=dpr)
            if img is not None:
                pt.drawImage(w - side, 0, img)
        if drip:
            eh = scaled(self.DRIP_EDGE_H)
            dried = effects.blood(P['accent'])
            img = effects.mask_tile('drip-edge', self._step(w, up=True), eh,
                                    (dried.darker(120), dried), alpha=0.9, anchor='top',
                                    ramp=self.DRIP_RAMP, dpr=dpr)
            if img is not None:
                pt.drawImage(0, 0, img)
        pt.end()

    def paintEvent(self, ev):
        mode = self.property('bgmode')
        if mode == 'art':
            super().paintEvent(ev)
            self._paint_pieces()
            return
        pt = QPainter(self)
        pt.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        path = QPainterPath()
        path.addRoundedRect(r, R['panel'], R['panel'])
        if mode == 'gradient':
            g = QLinearGradient(0.0, 0.0, r.width(), 0.0)
            a, b = (QColor(x) for x in GRAD['dusk'])
            g.setColorAt(0.0, a)
            g.setColorAt(1.0, b)
            pt.fillPath(path, QBrush(g))
        else:
            pt.fillPath(path, QColor(P['surface']))
            pt.setPen(QPen(QColor(P['border_card']), 1))
            pt.drawPath(path)
        pt.end()


class StageWidget(DashWidget):
    """The top of Home (w-85): one game's art at Cinematic, Wide or Banner
    size, and a Continue row of the most recently played games. Focus on a
    tile (pad, keyboard) or the mouse resting on one moves the stage there;
    nothing moves on its own. The row lies on the art at Cinematic with the
    Row on art style and under it otherwise (Clean, Wide, Banner). It's kept
    across fills, so moving the stage only repaints the art and never takes
    focus off the row. Pinned art (w-90) keeps one game on it: the row stops
    moving it while that game is in the library, and a running game still
    wins."""
    KIND, TITLE = 'stage', "Stage"
    FRAMED = False
    moved = pyqtSignal()                  # the stage shows another game (For you now asks again)
    FOCUS_DWELL, HOVER_DWELL = 140, 350
    RECENT = 8

    def __init__(self, parent=None):
        super().__init__(parent)
        self.art = StageArt()
        self.body.addWidget(self.art)
        self.row: 'ShelfRow | None' = None
        self._hub = None
        self._view = None
        self._vh = 850                           # the Home viewport's height
        self._placed = None                      # what the parts are laid out for
        self.style_, self.bg = 'row', 'art'
        self.pin_slug: str | None = None         # Pinned art's slug, as saved
        self._pin_game: dict | None = None       # ... while that game is in the library
        self.picked: dict | None = None          # Pick for me's game, while it's on the stage
        self.pick_vibe = 'any'
        self.on_height = None                    # called when the art's height changes
        self.density = DASH_DENSITY['comfortable']
        self._dwell = Dwell(self.FOCUS_DWELL, self._follow, self)
        self._clock = QTimer(self)               # Now playing's minutes, while pinned
        self._clock.setInterval(20000)
        self._clock.timeout.connect(self.art.tick)

    def bind(self, hub):
        self._hub = hub
        view = self._view = hub.homeview
        self.art.play.connect(view.play)
        self.art.open.connect(view.activated)
        self.art.menu.connect(self._menu)
        row = self.row = view.make_shelf("Continue", [], 'wide')
        row.mark_resume()
        self.art.layout().addWidget(row)         # parented before anything shows it
        row.focused.connect(self._row_focus)
        row.hovered.connect(self._row_hover)
        row.unhovered.connect(self._row_unhover)
        view.viewport().installEventFilter(self)
        self.art.installEventFilter(self)
        self._place(self.size_ if self.size_ in DASH_SIZES['stage'] else 'cinematic')

    def has_content(self, hub):
        return bool(_visible_games(hub))

    def fill(self, hub):
        games = _visible_games(hub)
        self.style_ = self.options.get('style', 'row')
        self.bg = self.options.get('bg', 'art')
        it = next((i for i in hub.prefs.dashboard if i.get('id') == 'stage'), {})
        self.pin_slug = stage_pin(it.get('pin')) if self.bg == 'pinned' else None
        self._pin_game = next((g for g in games if g.get('slug') == self.pin_slug),
                              None) if self.pin_slug else None
        # A pinned game that's gone keeps its pin; the row moves the stage again.
        self.art.pin_slug = self.pin_slug if self._pin_game is not None else None
        self._place(self.size_)
        self.art.set_bg(self.bg)
        shown = featured_games(games, max(1, len(games)))
        if self.picked is not None:
            # A live pick stays (and beats the pin) until it starts or is gone.
            fresh = next((g for g in games if g.get('slug') == self.picked.get('slug')), None)
            if fresh is None or fresh.get('playing') or fresh.get('launching'):
                self._drop_pick()
            else:
                self.picked = fresh
        top = self.picked or self._pin_game
        if top is not None:
            shown = [top] + [g for g in shown if g is not top]
        self.art.set_games(shown)
        if top is not None:
            self.art.show_game(top)              # nothing while a game runs (Now playing)
        self.art.setVisible(bool(self.art.games))
        if self.art.is_pinned():
            if not self._clock.isActive():
                self._clock.start()
        else:
            self._clock.stop()
        if self.row is None:
            return
        recent = sorted((g for g in games if g.get('last_played')),
                        key=lambda g: g['last_played'], reverse=True)[:self.RECENT]
        view, row = hub.homeview, self.row
        view._untrack(row)
        row.set_games(recent, lambda g: view._tile(g, row.tile_w, row.kind))
        view._track(row)
        row.setVisible(bool(recent))

    def set_editing(self, on: bool, size: str, shelf: str | None = None):
        super().set_editing(on, size, shelf)
        self._place(size)

    def set_density(self, d: dict):
        self.density = d
        self.art.layout().setContentsMargins(d['art_side'], d['art_tb'], d['art_side'],
                                             d['art_tb'])
        self._placed = None
        self._place(self.size_)

    # ---- Pick for me (w-91) ----
    def show_pick(self, g: dict, vibe: str = 'any') -> bool:
        """Spin: the pick takes the stage, even over Pinned art (whose pin
        is never written and comes back when you leave Home); a running game
        still wins. It launches nothing. False when it can't show."""
        if not g.get('slug') or self.art.pinned is not None:
            return False
        before = self.art.game.get('slug')
        self.picked, self.pick_vibe = g, vibe if vibe in VIBE_LABELS else 'any'
        pin = self._pin_game
        self.art.pick_slug = g['slug']
        self.art.pick_text = pick_kicker(self.pick_vibe, (pin.get('display_name') or pin['slug'])
                                         if pin is not None else None)
        if g['slug'] == before:
            self.art._show(animate=False)        # the kicker says it's a pick now
        else:
            self.art.show_game(g)
        self.moved.emit()                        # For you now drops it; Your save follows
        return True

    def pin_title(self) -> str | None:
        """The pinned game's title while a pick covers it."""
        pin = self._pin_game
        return (pin.get('display_name') or pin['slug']) if pin is not None and self.picked \
            else None

    def _drop_pick(self) -> bool:
        had = self.picked is not None
        self.picked, self.art.pick_slug, self.art.pick_text = None, None, ''
        return had

    def clear_pick(self):
        """The pick ends (leaving Home): the stage goes back to what it
        showed, a pin included."""
        if not self._drop_pick():
            return
        if self._hub is not None:
            self.art.games, self.art.i = [], 0   # not "keep the game shown": start over
            self.fill(self._hub)
        self.moved.emit()

    # ---- pinned art (w-90) ----
    def pinned(self) -> bool:
        """Pinned art and its game shown: the row doesn't move the stage."""
        return self._pin_game is not None

    def pin(self, g: dict):
        """Pin to Stage (the ⋮ menu): Pinned art with this game."""
        if g.get('slug'):
            self._set_bg('pinned', g['slug'])

    def unpin(self):
        """Unpin from Stage: back to Game art, following the row."""
        self._set_bg('art', None)

    def _set_bg(self, bg: str, pin: str | None):
        hub = self._hub
        if hub is None:
            return
        items = [dict(i) for i in hub.prefs.dashboard]
        it = next((i for i in items if i.get('id') == 'stage'), None)
        if it is None:
            return
        it['bg'] = bg
        if pin:
            it['pin'] = pin
        else:
            it.pop('pin', None)
        hub.prefs.dashboard = items
        hub.prefs.save()
        hub.dashboard.refresh(['stage'])

    def menu_stage(self, game: dict) -> str | None:
        """What the ⋮ menu offers for the Stage: 'unpin' while the pinned
        game shows, else 'pin'; nothing on the gradient or Plain."""
        if self.bg not in ('art', 'pinned') or not game.get('slug'):
            return None
        return 'unpin' if self.pinned() and game.get('slug') == self.pin_slug else 'pin'

    def _menu(self, game: dict, pos):
        hub = self._hub
        if hub is not None:
            hub._show_menu(game, pos, stage=self.menu_stage(game))

    # ---- size, style ----
    def on_art(self, size: str | None = None) -> bool:
        """The Continue row lies on the art: Cinematic with Row on art."""
        return (size or self.size_) == 'cinematic' and self.style_ == 'row'

    def _place(self, size: str):
        """The row on the art or under it, its fades and title ink; the
        art's height. Moving the row keeps pad focus on it (w-85)."""
        self.size_ = size
        on_art = self.on_art(size)
        key = (size, on_art, self.style_, self.bg, id(self.density))
        if key != self._placed and self.row is not None:
            self._placed = key
            row, d = self.row, self.density
            f = QApplication.focusWidget()
            had = f if f is not None and row.isAncestorOf(f) else None
            if row.parentWidget() is not (self.art if on_art else self):
                (self.body if on_art else self.art.layout()).removeWidget(row)
                (self.art.layout() if on_art else self.body).addWidget(row)
                row.show()                       # now, not a pass later (w-57)
            clean = size == 'cinematic' and not on_art
            gap = d['row_gap'] if on_art else \
                max(0, d['clean_gap'] - self.body.spacing()) if clean else SP['2']
            row.layout().setContentsMargins(0, gap, 0, 0)
            for side, fade in row.fades.items():
                fade.grad = None
                if not on_art:
                    fade.role = 'bg'             # a shelf on the page
                elif self.bg == 'gradient':
                    fade.role, fade.grad = 'accent', ('dusk', 0 if side == 'left' else 1)
                else:
                    fade.role = 'surface' if self.bg == 'surface' else 'scrim'
                fade.update()
            for lab in (row.name_label, row.count_label):
                if lab is not None:
                    lab.style().unpolish(lab)
                    lab.style().polish(lab)
            if had is not None and alive(had):
                had.setFocus(Qt.FocusReason.OtherFocusReason)
        self.art.set_size(size)
        self._sync_height()

    def _sync_height(self):
        h = stage_height(self.size_, self._vh, self.style_, self.bg)
        lay = self.art.layout()
        h = max(h, lay.minimumSize().height())
        if h != self.art.minimumHeight() or h != self.art.maximumHeight():
            self.art.setFixedHeight(h)
            if self.on_height is not None:
                self.on_height()

    def eventFilter(self, obj, ev):
        if ev.type() == QEvent.Type.Resize and self._view is not None \
                and obj is self._view.viewport():
            self._vh = ev.size().height()
            self._sync_height()
        elif ev.type() == QEvent.Type.LayoutRequest and obj is self.art:
            # A logo that arrives later (or Appearance → Size) can need more
            # than the height it has: grow rather than squeeze the row.
            self._sync_height()
        return False

    # ---- the row moves the stage ----
    def _row_focus(self, tile):
        if not self.pinned():
            self._dwell.push(tile.game, self.FOCUS_DWELL)

    def _row_hover(self, tile):
        if not self.pinned():
            self._dwell.push(tile.game, self.HOVER_DWELL)

    def _row_unhover(self, tile):
        if self._dwell.timer.isActive() and self._dwell.value is tile.game:
            self._dwell.cancel()

    def _follow(self, g):
        if g is not None and alive(self) and not self.pinned():
            before = self.art.game.get('slug')
            picked = self._drop_pick()           # the row moving the stage ends a pick
            self.art.show_game(g)
            if picked and self.art.game.get('slug') == before:
                self.art._show(animate=False)    # same game: just its kicker
            if picked or self.art.game.get('slug') != before:
                self.moved.emit()


# Siblings, imported last: they import this module too, and every use
# below is inside a function, so the cycle resolves at call time.
from nexus.picks import featured_games  # noqa: E402
from .art import scaled_logo  # noqa: E402
from .gameinfo import live_kicker, play_enabled  # noqa: E402
from .shelves import ShelfRow  # noqa: E402
from .widgets import clear_layout, label, set_glyph_icon  # noqa: E402
