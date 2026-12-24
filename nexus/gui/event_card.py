"""The cards of Settings › Special events (2026-12-08, canvas Option A).

One `EventCard` for every state. Its banner is painted in the event's own
colours, so it is a taste of the theme whatever app theme is worn: the
game's Steam art where the event has an app id (cached by ArtCache, asked
for only once the card shows), else the event's own motif (its background
texture, or snow), with the name in the event's display face, its Looks as
chips and a small window drawn in the Look (`ThemeSample`). Under it, in the
app's theme, a line of what the event changes and its actions.

  now     banner (tall) + sample, or the event's own stage picture
          (assets/events/<key>/stage.webp) in its place + footer: highlights, Try it / Wearing, Open ›
  coming  short banner, a teaser: when it opens, the game, "In N days"
  past    a quiet row: a motif strip, name and dates, Use this look / Open ›

A SettingRow underneath, so search, links and flashing work as on every row;
`title` is the name and `desc` the line under it."""

import math
from datetime import date

from PyQt6.QtCore import pyqtSignal, QPointF, QRectF, Qt
from PyQt6.QtGui import (QBrush, QColor, QFont, QLinearGradient, QPainter, QPainterPath, QPen,
    QRadialGradient)
from PyQt6.QtWidgets import QHBoxLayout, QPushButton, QVBoxLayout, QWidget

from nexus import events
from nexus.platform import profile

from . import effects, snow
from .art import ART
from .deals import steam_hero_url
from .event_panel import Chip, game_line, dates_line
from .settings_controls import SettingRow
from .theme import CORNERS, event_face, FONTS, FS, LOOK, P, R, scaled, SP, THEMES
from .widgets import label

NOW_H, COMING_H, PAST_W, PAST_H = 184, 112, 96, 56
SAMPLE_W, SAMPLE_H = 200, 124
NARROW = 520                      # below this card width the sample hides

# (knob, value) -> a few words for the footer's "what it changes" line
PHRASES = {
    ('background', 'snow'): "snow on Home and Theatre",
    ('background', 'stone'): "stone background", ('background', 'grain'): "grain background",
    ('background', 'dots'): "dotted background", ('background', 'tint'): "tinted background",
    ('cover_screen', 'crack'): "cracked covers", ('cover_screen', 'subtle'): "screened covers",
    ('home_widget', 'advent'): "the Advent widget on Home",
    ('home_widget', 'countdown'): "a countdown on Home",
    ('theatre_bg', 'record'): "a record in Theatre", ('theatre_bg', 'nave'): "the nave in Theatre",
    ('theatre_intro', True): "an intro in Theatre",
    ('play_style', 'drip'): "a drip on Play", ('play_ticket', True): "a ticket Play button",
    ('logo', 'drip'): "a dripping logo", ('logo', 'vertical'): "a Japanese wordmark",
    ('logo', 'seal'): "a seal wordmark", ('jp_accents', True): "Japanese accents",
    ('era_shelf', True): "your Library by decade", ('tour', True): "a town a night",
    ('confetti', True): "confetti when a game starts", ('sounds', True): "music with its films",
}


def highlights(ev, knobs: dict, most: int = 4) -> str:
    """"Stone background · cracked covers · …": what the event changes now,
    in KNOBS order, at most `most` pieces."""
    out = [PHRASES[(k, knobs.get(k))] for k in events.KNOBS
           if k in ev.knobs and (k, knobs.get(k)) in PHRASES]
    text = " · ".join(out[:most])
    return text[:1].upper() + text[1:]


def days_to(ev, today: date) -> int:
    """Days until a coming event opens (0 when it is on or past)."""
    from . import seasons
    first = seasons._span(ev, today)[0]
    return max(0, (first - today).days)


def palette(ev) -> dict:
    """The event's first Look as colours: its theme's palette plus accent and
    partner. The event's own themes first (they need not be registered)."""
    look = ev.looks[0] if ev.looks else {}
    pal = next((t for t in ev.themes if t.get('key') == look.get('theme')), None)
    if pal is None:
        pal = THEMES.get(look.get('theme'), ('', {}))[1]
    base = {k: pal.get(k, P.get(k, P['bg'])) for k in
            ('base', 'surface', 'overlay', 'overlay_hi', 'text', 'subtle', 'muted')}
    accent = look.get('accent') or P['accent']
    partner = look.get('partner')
    base['accent'] = accent if accent.startswith('#') else P['accent']
    base['partner'] = partner if partner and partner.startswith('#') else base['accent']
    base['corners'] = look.get('corners', 'default')
    base['glow'] = look.get('glow', 'subtle')
    return base


def motif(ev) -> str:
    """What the banner paints when there is no art: the event's background
    knob, snow when one of its Looks snows, else grain."""
    bg = ev.knobs.get('background')
    if bg == 'snow' or any(lk.get('snow') is True for lk in ev.looks):
        return 'snow'
    return bg if bg in ('stone', 'grain', 'dots', 'tint') else 'grain'


def flakes(w: int, h: int, seed: int, size: float = 1.0) -> list[tuple]:
    """A still snowfall for a card: (x, y, r, alpha), denser than the
    window's layer (snow.flake_field per area), folded into the height."""
    field = snow.flake_field(w, h * 10, seed)
    return [(snow.draw_x(f), f.y % h, f.r * size, min(1.0, f.a * 1.3)) for f in field]


def _rounded(rect: QRectF, r: float) -> QPainterPath:
    path = QPainterPath()
    path.addRoundedRect(rect, r, r)
    return path


class EventBanner(QWidget):
    """The event's colours, its art or motif, and a scrim on the left so the
    words on it read. Children (the words, the sample) are laid on top."""
    STAGE = 0.94                  # the stage picture's height, as a share of the banner's

    def __init__(self, ev, height: int, art: bool = True, stage: bool = False):
        super().__init__()
        self.ev, self.pal, self.kind = ev, palette(ev), motif(ev)
        self.stage = stage and effects.art_image(ev.key, 'stage', 64) is not None
        self.url = steam_hero_url(ev.appid) if art and not self.stage else None
        self._path = None
        self._pm = None
        self._asked = False
        self._tile = None
        self._flakes = None
        self.round_top_only = True
        self.setFixedHeight(scaled(height))
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)

    def art_shown(self) -> bool:
        return self._pm is not None and not LOOK['contrast']

    def stage_shown(self) -> bool:
        """The event's own rendered stage stands on the right."""
        return self.stage and not LOOK['contrast']

    def showEvent(self, e):
        super().showEvent(e)
        if self.url and not self._asked:          # asked once, and only on screen
            self._asked = True
            path = ART.cached(self.url)
            if path:
                self._got(path)
            else:
                ART.fetch(self.url, self._got)

    def _got(self, path):
        try:
            self._path = path
            self._decode()
        except RuntimeError:                      # the card is gone
            pass

    def _art_size(self):
        h = self.height()
        return max(1, int(h * 3840 / 1240)), h   # library_hero's shape, fitted to the height

    def _decode(self):
        if not self._path:
            return
        w, h = self._art_size()
        pm = ART.peek(self._path, w, h)
        if pm is not None:
            self._pm = pm
            self.update()
            return
        want = (self._path, w, h)
        ART.request(self._path, w, h, lambda pm, k=want: self._decoded(k, pm))

    def _decoded(self, key, pm):
        if pm is not None and key == (self._path, *self._art_size()):
            self._pm = pm
            self.update()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._flakes = None
        if self._path and self._pm is not None and self._pm.height() != self.height():
            self._decode()

    def set_art(self, pm):
        """Tests and the gallery: the art as a pixmap (None: the motif)."""
        self._pm = pm
        self.update()

    def _texture(self):
        if self._tile is None and self.kind in ('stone', 'grain', 'dots', 'tint'):
            p = self.pal
            self._tile = effects.texture_tile(self.kind, 'full', (p['muted'], p['accent'],
                                                                  p['partner']),
                                              self.devicePixelRatioF()) or False
        return self._tile or None

    def paintEvent(self, _e):
        pt = QPainter(self)
        pt.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect())
        r = float(R['card'])
        clip = QPainterPath()
        if self.round_top_only:
            clip.addRoundedRect(rect.adjusted(0, 0, 0, r), r, r)
        else:
            clip.addRoundedRect(rect, r, r)
        pt.setClipPath(clip)
        p = self.pal
        pt.fillRect(rect, QColor(p['base']))
        if self.art_shown():                      # right-aligned, cropped to the height
            pm = self._pm
            dpr = pm.devicePixelRatioF() or 1.0
            w = pm.width() / dpr
            pt.drawPixmap(QRectF(rect.right() - w, 0, w, rect.height()), pm,
                          QRectF(pm.rect()))
        else:
            self._paint_motif(pt, rect)
        g = QLinearGradient(rect.left(), 0, rect.right(), 0)   # the scrim
        base = QColor(p['base'])
        g.setColorAt(0.0, base)
        g.setColorAt(0.35, base)
        clear = QColor(base)
        clear.setAlpha(60 if self.art_shown() else 0)
        g.setColorAt(0.8, clear)
        clear.setAlpha(0)
        g.setColorAt(1.0, clear)
        pt.fillRect(rect, QBrush(g))
        if self.stage_shown() and self.width() >= scaled(NARROW):
            self._paint_stage(pt, rect)
        pt.end()

    def _paint_stage(self, pt, rect):
        """The lit stage, standing on the banner's lower edge in a warm pool
        of light."""
        h = rect.height() * self.STAGE
        img = effects.art_image(self.ev.key, 'stage', math.ceil(h * max(1.0, self.devicePixelRatioF())))
        w = h * img.width() / img.height()
        at = QRectF(rect.right() - w - scaled(SP['5']), rect.bottom() - h, w, h)
        glow = QRadialGradient(at.center(), w * 0.62)
        c = QColor(self.pal['accent'])
        for stop, alpha in ((0.0, 0.34), (0.55, 0.12), (1.0, 0.0)):
            c.setAlphaF(alpha)
            glow.setColorAt(stop, c)
        pt.fillRect(rect, QBrush(glow))
        pt.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        pt.drawImage(at, img)

    def _paint_motif(self, pt, rect):
        if self.kind == 'snow':
            if self._flakes is None:
                self._flakes = flakes(int(rect.width()), int(rect.height()), len(self.ev.key))
            pt.setPen(Qt.PenStyle.NoPen)
            ink = QColor(self.pal['text'])
            for f in self._flakes:
                ink.setAlphaF(f[3])
                pt.setBrush(ink)
                pt.drawEllipse(QPointF(f[0], f[1]), f[2], f[2])
            return
        tile = self._texture()
        if tile is not None:
            pt.fillRect(rect, QBrush(tile))


class ThemeSample(QWidget):
    """A small window in the event's Look: its surface and corners, the
    wordmark, a cover (cracked, when the event cracks them), two lines of
    text and Play in the accent (with its drip), on the event's motif."""

    def __init__(self, ev):
        super().__init__()
        self.ev, self.pal = ev, palette(ev)
        self.setFixedSize(scaled(SAMPLE_W), scaled(SAMPLE_H))
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setToolTip(f"A taste of {ev.name}")
        self._tile = None

    def paintEvent(self, _e):
        p, k = self.pal, self.ev.knobs
        pt = QPainter(self)
        pt.setRenderHint(QPainter.RenderHint.Antialiasing)
        box = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        radius = R['control'] * CORNERS.get(p['corners'], 1.0)
        shape = _rounded(box, radius)
        if p['glow'] != 'off' and not LOOK['contrast'] and LOOK['glow'] > 0:
            halo = QColor(p['accent'])
            for i, a in ((3, 26), (2, 40), (1, 60)):
                halo.setAlpha(a)
                pt.setPen(QPen(halo, i * 1.5))
                pt.drawPath(shape)
        pt.setPen(QPen(QColor(p['overlay_hi']), 1))
        pt.setBrush(QColor(p['surface']))
        pt.drawPath(shape)
        pt.save()
        pt.setClipPath(shape)
        bg = motif(self.ev)
        if bg in ('stone', 'grain', 'dots', 'tint'):
            if self._tile is None:
                self._tile = effects.texture_tile(bg, 'subtle', (p['muted'], p['accent'],
                                                                 p['partner']),
                                                  self.devicePixelRatioF()) or False
            if self._tile:
                pt.fillRect(box, QBrush(self._tile))
        elif bg == 'snow':
            ink = QColor(p['text'])
            pt.setPen(Qt.PenStyle.NoPen)
            for x, y, r, a in flakes(int(box.width()), int(box.height()), 5, 0.5):
                ink.setAlphaF(a * 0.8)
                pt.setBrush(ink)
                pt.drawEllipse(QPointF(x, y), r, r)
        pt.restore()
        s = self.width() / SAMPLE_W
        # wordmark
        font = QFont(event_face(self.ev))
        font.setPixelSize(max(8, int(13 * s)))
        pt.setFont(font)
        pt.setPen(QColor(p['text']))
        mark = QRectF(box.left() + 10 * s, box.top() + 6 * s, 120 * s, 18 * s)
        pt.drawText(mark, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, "NEXUS")
        pt.setPen(Qt.PenStyle.NoPen)
        pt.setBrush(QColor(p['accent']))
        if k.get('logo') == 'drip':
            pt.drawRoundedRect(QRectF(box.left() + 30 * s, mark.bottom() - 2 * s,
                                      2.5 * s, 6 * s), 1.2 * s, 1.2 * s)
        elif k.get('home_widget') == 'advent' or bg == 'snow':
            pt.drawEllipse(QPointF(box.left() + 62 * s, box.top() + 11 * s), 2.2 * s, 2.2 * s)
        # cover
        cover = QRectF(box.left() + 10 * s, box.top() + 30 * s, 50 * s, 80 * s)
        pt.setBrush(QColor(p['overlay']))
        pt.setPen(QPen(QColor(p['overlay_hi']), 1))
        pt.drawRoundedRect(cover, radius * 0.6, radius * 0.6)
        if k.get('cover_screen') == 'crack':
            pt.setPen(QPen(QColor(p['subtle']), 1))
            c = cover
            pts = [QPointF(c.left() + c.width() * x, c.top() + c.height() * y) for x, y in
                   ((0.62, 0.0), (0.5, 0.28), (0.66, 0.42), (0.38, 0.7), (0.52, 1.0))]
            for a, b in zip(pts, pts[1:]):
                pt.drawLine(a, b)
        # text lines
        pt.setPen(Qt.PenStyle.NoPen)
        pt.setBrush(QColor(p['overlay_hi']))
        x0 = cover.right() + 12 * s
        pt.drawRoundedRect(QRectF(x0, cover.top() + 40 * s, 96 * s, 5 * s), 2.5 * s, 2.5 * s)
        pt.drawRoundedRect(QRectF(x0, cover.top() + 50 * s, 66 * s, 5 * s), 2.5 * s, 2.5 * s)
        # Play
        play = QRectF(x0, cover.bottom() - 16 * s, 44 * s, 16 * s)
        pt.setBrush(QColor(p['accent']))
        pr = min(play.height() / 2, radius * 0.8)
        pt.drawRoundedRect(play, pr, pr)
        if k.get('play_style') == 'drip':
            pt.drawRoundedRect(QRectF(play.left() + 12 * s, play.bottom() - 1, 3 * s, 7 * s),
                               1.5 * s, 1.5 * s)
        f2 = QFont(FONTS.ui)
        f2.setPixelSize(max(7, int(9 * s)))
        pt.setFont(f2)
        pt.setPen(QColor(_on(p['accent'])))
        pt.drawText(play, Qt.AlignmentFlag.AlignCenter, "Play")
        pt.end()


def _strip(lay):
    """Empty a layout and the layouts in it (its widgets stay, to be laid
    again), then let it go."""
    if lay is None:
        return
    while lay.count():
        _strip(lay.takeAt(0).layout())
    lay.deleteLater()


def _on(hex_colour: str) -> str:
    """Dark or light text on a colour, whichever reads."""
    c = QColor(hex_colour)
    lum = 0.2126 * c.redF() + 0.7152 * c.greenF() + 0.0722 * c.blueF()
    return '#141414' if lum > 0.55 else '#ffffff'


class EventCard(SettingRow):
    """One event on Settings › Special events. `state` is now / coming /
    past; `worn`: one of its Looks is worn now. Signals carry the event key."""
    tried = pyqtSignal(str)
    used = pyqtSignal(str)
    opened = pyqtSignal(str)

    def __init__(self, ev, state: str, line: str, *, knobs: dict, worn: bool = False,
                 today: date | None = None, keywords: str = ''):
        today = today or profile.today()
        self.ev, self.state, self.line = ev, state, line
        sub = self.subline(ev, state, today)
        super().__init__(ev.name, sub, None, keywords=f"{line} {keywords}", key=ev.key)
        self.setObjectName("EventCard")
        self.rule.setFixedHeight(0)               # cards stand apart: no hairline
        self.pal = palette(ev)
        outer = self.layout()
        while outer.count() > 1:                   # SettingRow's own row: rebuilt below
            _strip(outer.takeAt(1).layout())
        outer.setSpacing(0)
        self.error.hide()
        self.note.hide()
        self.banner = self.sample = self.kicker = self.pill = None
        self.btn_try = self.btn_open = self.btn_use = self.wearing = None
        if state == 'past':
            self._build_past(outer, worn)
        else:
            self._build_banner(outer, state, today)
            if state == 'now':
                self._build_footer(outer, knobs, worn)
        self.setAccessibleName(f"{ev.name}. {line}. {sub}")

    @staticmethod
    def subline(ev, state: str, today: date) -> str:
        """The line under the name: the game it was made for (and when it is
        out, and free to play), else the dates; a past event says when it ran."""
        if state == 'past':
            return dates_line(ev, today) + game_line(ev, today)
        if ev.game:
            text = game_line(ev, today)[3:]
            return text + (" · free to play" if ev.free and state == 'now' else "")
        return dates_line(ev, today)

    def _words(self, lay, state):
        p = self.pal
        self.kicker = label(self.line.upper(), "EventKicker")
        self.kicker.setStyleSheet(f"color: {p['accent']}; font-size: {FS['2xs']}px;"
                                  " letter-spacing: 1.5px; background: transparent;")
        size = scaled(FS['wall_sm'] if state == 'now' else FS['big'])
        self.title.setText(self.ev.name)
        self.title.setStyleSheet(f"color: {p['text']}; font-family: '{event_face(self.ev)}';"
                                 f" font-size: {size}px; background: transparent;")
        self.title.setWordWrap(False)
        self.desc.setStyleSheet(f"color: {p['subtle']}; font-size: {FS['sm']}px;"
                                " background: transparent;")
        lay.addWidget(self.kicker)
        lay.addWidget(self.title)
        lay.addWidget(self.desc)
        self.desc.setVisible(bool(self.desc.text()))

    def _build_banner(self, outer, state, today):
        ev, p = self.ev, self.pal
        self.banner = EventBanner(ev, NOW_H if state == 'now' else COMING_H, stage=state == 'now')
        self.banner.round_top_only = state == 'now'
        outer.addWidget(self.banner)
        row = QHBoxLayout(self.banner)
        row.setContentsMargins(SP['6'], SP['4'], SP['4'], SP['4'])
        row.setSpacing(SP['4'])
        words = QVBoxLayout()
        words.setSpacing(SP['0_5'])
        words.addStretch(1)
        self._words(words, state)
        if state == 'now':
            chips = QHBoxLayout()
            chips.setSpacing(SP['2'])
            chips.setContentsMargins(0, SP['1_5'], 0, 0)
            for lk in ev.looks:
                chips.addWidget(Chip(lk, small=True))
            names = ", ".join(lk['name'] for lk in ev.looks)
            looks = label(("Looks: " if len(ev.looks) > 1 else "Look: ") + names)
            looks.setStyleSheet(f"color: {p['muted']}; font-size: {FS['xs']}px;"
                                " background: transparent;")
            chips.addWidget(looks)
            chips.addStretch(1)
            words.addLayout(chips)
        words.addStretch(1)
        row.addLayout(words, 1)
        if state == 'now':
            self.sample = ThemeSample(ev)
            row.addWidget(self.sample, 0, Qt.AlignmentFlag.AlignVCenter)
            self.sample.setVisible(not self.banner.stage_shown())
        else:
            n = days_to(ev, today)
            self.pill = label("Tomorrow" if n == 1 else f"In {n} days", "EventPill")
            self.pill.setStyleSheet(
                f"color: {p['text']}; background: {p['overlay']}; border-radius: 11px;"
                f" padding: 3px 10px; font-size: {FS['xs']}px;")
            row.addWidget(self.pill, 0, Qt.AlignmentFlag.AlignVCenter)

    def _build_footer(self, outer, knobs, worn):
        foot = QWidget()
        foot.setObjectName("EventFoot")
        foot.setStyleSheet(f"#EventFoot {{ background: {P['surface']};"
                           f" border-bottom-left-radius: {R['card']}px;"
                           f" border-bottom-right-radius: {R['card']}px; }}")
        foot.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        row = QHBoxLayout(foot)
        row.setContentsMargins(SP['4'], SP['2_5'], SP['4'], SP['2_5'])
        row.setSpacing(SP['2'])
        self.changes = label(highlights(self.ev, knobs), "Muted", wrap=True)
        row.addWidget(self.changes, 1)
        if worn:
            self.wearing = label("Wearing", "EventPill")
            self.wearing.setStyleSheet(f"color: {P['text']}; background: {P['accent_16']};"
                                       " border-radius: 11px; padding: 4px 12px;")
            row.addWidget(self.wearing)
        else:
            self.btn_try = QPushButton("Try it")
            self.btn_try.setObjectName("Primary")
            self.btn_try.setAccessibleName(f"Try {self.ev.name}")
            self.btn_try.clicked.connect(lambda: self.tried.emit(self.ev.key))
            row.addWidget(self.btn_try)
        self._open_btn(row)
        outer.addWidget(foot)

    def _open_btn(self, row):
        self.btn_open = QPushButton("Open ›")
        self.btn_open.setAccessibleName(f"Open {self.ev.name}")
        self.btn_open.clicked.connect(lambda: self.opened.emit(self.ev.key))
        row.addWidget(self.btn_open)

    def _build_past(self, outer, worn):
        box = QWidget()
        box.setObjectName("EventPast")
        box.setStyleSheet(f"#EventPast {{ background: {P['surface']};"
                          f" border-radius: {R['card']}px; }}")
        box.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        row = QHBoxLayout(box)
        row.setContentsMargins(SP['3'], SP['3'], SP['4'], SP['3'])
        row.setSpacing(SP['3'])
        self.banner = EventBanner(self.ev, PAST_H, art=False)
        self.banner.round_top_only = False
        self.banner.setFixedWidth(scaled(PAST_W))
        row.addWidget(self.banner)
        texts = QVBoxLayout()
        texts.setSpacing(SP['0_5'])
        self.title.setObjectName("RowTitle")
        texts.addWidget(self.title)
        texts.addWidget(self.desc)
        row.addLayout(texts, 1)
        if worn:
            self.wearing = label("Wearing", "Muted")
            row.addWidget(self.wearing)
        else:
            self.btn_use = QPushButton("Use this look")
            self.btn_use.clicked.connect(lambda: self.used.emit(self.ev.key))
            row.addWidget(self.btn_use)
        self._open_btn(row)
        outer.addWidget(box)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if self.sample is not None:
            self.sample.setVisible(self.width() >= scaled(NARROW)
                                   and not self.banner.stage_shown())

    def mouseDoubleClickEvent(self, e):
        if self.state != 'coming':
            self.opened.emit(self.ev.key)
        super().mouseDoubleClickEvent(e)
