"""The Deals page (Game-db): wishlist deals, upcoming releases, backlog."""

import html
import re
import time
from datetime import datetime

from PyQt6.QtCore import pyqtSignal, QEvent, QPoint, QRectF, QSize, Qt, QTimer, QUrl
from PyQt6.QtGui import (QColor, QDesktopServices, QFont, QFontMetrics, QPainter, QPainterPath,
    QPixmap)
from PyQt6.QtWidgets import (QApplication, QComboBox, QFrame, QGraphicsOpacityEffect,
    QGridLayout, QHBoxLayout,
    QLabel, QLineEdit, QMenu, QProgressBar, QPushButton, QScrollArea, QSizePolicy, QVBoxLayout,
    QWidget)

from nexus import freebies, gamedb, hypervisor, localdeals, pipeline
from nexus.features import has

from .fmt import fmt_ago
from . import deal_model
from .theme import FONTS, FS, G, P, PILL_H, pill_qss, R, SOFT_TAG_H, SP


def slim_bar() -> QProgressBar:
    """The Downloads card's slim progress bar (CardProgress), for a deal
    on its way (w-193); set_bar fills it."""
    bar = QProgressBar()
    bar.setObjectName("CardProgress")
    bar.setTextVisible(False)
    bar.setFixedHeight(4)
    bar.setRange(0, 1000)
    return bar


def set_bar(bar: QProgressBar, frac):
    """Shown with `frac` (0..1), hidden for None."""
    if frac is not None:
        bar.setValue(int(max(0.0, min(1.0, float(frac))) * 1000))
    bar.setVisible(frac is not None)


def _pill(text: str, role: str) -> QLabel:
    lab = label(text, None)
    tint = {'success': P['success_18'], 'warning': P['warning_18'], 'danger': P['danger_18'],
            'accent': P['accent_22']}.get(role, P['surface_2'])
    lab.setStyleSheet(pill_qss(tint, P.get(role, P['subtext'])))
    lab.setFixedHeight(PILL_H)
    return lab


def dim(w: QWidget, opacity: float = 0.5) -> None:
    """Fade a cancelled game's tile or row; it stays clickable."""
    fx = QGraphicsOpacityEffect(w)
    fx.setOpacity(opacity)
    w.setGraphicsEffect(fx)
    w.setProperty('dimmed', True)


def deal_was(price: dict) -> str | None:
    """The price before the discount, in the same format as currentStr
    ("€10.03" at -44% -> "€17.91")."""
    cur, cut = price.get('current'), price.get('cutPct')
    text = price.get('currentStr') or ''
    if cut and price.get('regularStr'):           # the Steam wishlist (w-256) knows it exactly
        return price['regularStr']
    if not cur or not cut or not 0 < cut < 100 or not re.search(r'\d', text):
        return None
    was = cur / (1 - cut / 100)
    sep = ',' if re.search(r'\d,\d{2}(?!\d)', text) else '.'
    return re.sub(r'\d[\d.,]*', f"{was:.2f}".replace('.', sep), text, count=1)


def deal_sort_key(sort: str):
    """A sort key for wishlist items. 'best' = on sale, at the all-time low,
    the biggest cut, then the best reviews."""
    def p(g):
        return g.get('price') or {}

    def rev(g):
        return (g.get('reviews') or {}).get('steamPercent') or 0
    if sort == 'discount':
        return lambda g: (-(p(g).get('cutPct') or 0), -rev(g))
    if sort == 'price':
        return lambda g: (p(g).get('current') is None, p(g).get('current') or 0)
    if sort == 'reviews':
        return lambda g: (-rev(g), -((g.get('reviews') or {}).get('metacritic') or 0))
    if sort == 'added':
        return lambda g: [-ord(c) for c in (g.get('dateAdded') or '')]
    if sort == 'name':
        return lambda g: (g.get('title') or '').casefold()
    return lambda g: (not p(g).get('onSale'), not p(g).get('atHistoricalLow'),
                      -(p(g).get('cutPct') or 0), -rev(g))


def deal_meta(item: dict) -> list[tuple[str, str | None]]:
    """(text, colour) bits for a deal's facts line: Proton tier, reviews,
    time to beat."""
    out = []
    tier = item.get('protonTier')
    if tier:
        out.append((tier.capitalize(), TIER_COLORS.get(tier, P['muted'])))
    rv = item.get('reviews') or {}
    if rv.get('steamPercent'):
        out.append((f"★ {rv['steamPercent']}%", None))
    elif rv.get('metacritic'):
        out.append((f"MC {rv['metacritic']}", None))
    hl = item.get('hltb') or {}
    if hl.get('main'):
        out.append((f"{hl['main']:g} h", None))
    return out


def meta_html(bits) -> str:
    dot = f" <span style='color:{P['overlay']}'>·</span> "
    return dot.join(f"<span style='color:{c}'>{html.escape(t)}</span>" if c else html.escape(t)
                    for t, c in bits)


def deal_links(item: dict, kind: str, base: str | None, installed: set):
    """(primary url, primary label, [(label, url)]) for a Game-db item.
    Only https links (or the configured local Game-db) are kept."""
    if kind == 'free':                        # a giveaway: its claim page, https only
        url = gamedb.safe_url(item.get('url'))
        return url, "Claim", ([(f"Claim on {item.get('store_label') or 'the store'}", url)]
                              if url else [])
    appid = item.get('appid')
    price = item.get('price') or {}
    best = price.get('best') or {}
    steam_page = gamedb.safe_url(item.get('steamUrl'))
    links: list[tuple[str, str]] = []
    if kind == 'tonight' and isinstance(appid, int):      # an id, never a path
        if appid in installed:
            primary, primary_label = f"steam://rungameid/{appid}", "Play"
        else:
            primary, primary_label = f"steam://install/{appid}", "Install in Steam"
        links.append((primary_label, primary))
    else:
        deal = gamedb.safe_url(best.get('url'))
        if deal:
            links.append((f"Open best deal ({best.get('shop') or 'keyshop'})", deal))
        gg = gamedb.safe_url(price.get('ggUrl'))
        if gg and gg != deal:
            links.append(("Compare on GG.deals", gg))
        primary = deal or steam_page
        primary_label = "Open deal" if deal else "Open on Steam"
    if steam_page:
        links.append(("Open on Steam", steam_page))
    itad = gamedb.safe_url(item.get('itadUrl'))             # the Steam wishlist's lowest price (w-256)
    if itad:
        links.append(("View on IsThereAnyDeal", itad))
    if base and appid:
        gdb = gamedb.safe_url(gamedb.detail_url(base, appid), base)
        if gdb:
            links.append(("Open in Game-db", gdb))
    return primary, primary_label, links


# A pipeline action's glyph on a deal surface's chip and menu (w-193).
DEAL_GLYPHS = {'pause': 'pause', 'resume': 'play', 'play': 'play', 'install': 'download',
                 'show': 'search', 'retry': 'reset', 'room': 'storage', 'verify': 'check',
                 'log': 'search', 'cancel': 'close'}


def action_items(status: dict | None, card: dict | None, emit) -> list[tuple]:
    """A pipeline status's actions as menu or sheet rows (text, glyph, fn):
    fn calls emit(action, card) (w-193). None without a card."""
    if not status or card is None:
        return []
    return [(text, G.get(DEAL_GLYPHS.get(a, 'check'), G['check']),
             lambda a=a: emit(a, card)) for a, text in status.get('actions') or ()]


def steam_hero_url(appid) -> str | None:
    return (f"https://shared.akamai.steamstatic.com/store_item_assets/steam/apps/{int(appid)}"
            "/library_hero.jpg") if str(appid or '').isdigit() else None


class DealArt(QWidget):
    """A deal's Steam header art with its badges painted on: the discount
    top-left, FitGirl / owned top-right, a countdown bottom-left."""

    def __init__(self, w: int, h: int, radius: int):
        super().__init__()
        self.setFixedSize(w, h)
        self.radius = radius
        self.round_all = False                         # all four corners (else the top two)
        self._pm: QPixmap | None = None
        self._path = None
        self._worn = None                              # the cover screen _pm wears
        self.top_left: list[tuple[str, str]] = []      # (text, role)
        self.top_right: list[tuple[str, str]] = []
        self.bottom_left: list[tuple[str, str]] = []
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

    def badges(self) -> list[str]:
        return [t for t, _r in self.top_left + self.top_right + self.bottom_left]

    def set_url(self, url: str | None):
        url = gamedb.safe_url(url)
        if not url:
            return
        path = ART.cached(url)
        if path:
            self._got(path)
        else:
            ART.fetch(url, self._got)

    def _got(self, path):
        try:
            self._path = path
            self._decode()
        except RuntimeError:                     # the tile is gone
            pass

    def _decode(self):
        if not self._path:
            return
        w, h = self.width(), self.height()
        self._worn = ArtCache.screen
        pm = ART.peek(self._path, w, h, screen=True)
        if pm is not None:
            self._pm = pm
            self.update()
            return
        want = (self._path, w, h, self._worn)
        ART.request(self._path, w, h, lambda pm, k=want: self._decoded(k, pm), screen=True)

    def _decoded(self, key, pm):
        if key == (self._path, self.width(), self.height(), self._worn) and pm is not None:
            self._pm = pm
            self.update()

    def resize_to(self, w: int, h: int):
        """New size; the old pixmap is drawn scaled until refresh_size() (the
        page calls it once a resize settles: decoding per pixel step flooded
        the decoder and evicted the library's art from the cache)."""
        if (w, h) != (self.width(), self.height()):
            self.setFixedSize(w, h)
            self.update()

    def refresh_size(self):
        pm = self._pm
        if pm is None or (pm.width(), pm.height()) != (self.width(), self.height()):
            self._decode()

    def _badge(self, pt, x, y, text, role, right=False, up=False):
        f = QFont(FONTS.ui, -1, QFont.Weight.DemiBold)
        f.setPixelSize(FS['xs'])
        pt.setFont(f)
        w = pt.fontMetrics().horizontalAdvance(text) + 14
        h = 20
        r = QRectF(x - w if right else x, y - h if up else y, w, h)
        if role == 'glass':
            bg = QColor(P['scrim']); bg.setAlphaF(0.78)
            fg = QColor(P['on_art'])
        else:
            bg, fg = QColor(P.get(role, P['accent'])), QColor(P['on_accent'])
        pt.setPen(Qt.PenStyle.NoPen)
        pt.setBrush(bg)
        pt.drawRoundedRect(r, h / 2, h / 2)
        pt.setPen(fg)
        pt.drawText(r, Qt.AlignmentFlag.AlignCenter, text)
        return w

    def paintEvent(self, ev):
        follow_screen(self)
        pt = QPainter(self)
        pt.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect())
        clip = QPainterPath()                      # rounded on top only
        clip.addRoundedRect(r if self.round_all else r.adjusted(0, 0, 0, self.radius),
                            self.radius, self.radius)
        pt.setClipPath(clip)
        pt.fillRect(r, QColor(P['surface_2']))
        if self._pm is not None:
            if self._pm.size() == self.size():
                pt.drawPixmap(0, 0, self._pm)
            else:                                  # mid-resize: scaled until re-decoded
                pt.drawPixmap(self.rect(), self._pm)
        pad = SP['2']
        x = pad
        for text, role in self.top_left:
            x += self._badge(pt, x, pad, text, role) + SP['1']
        x = self.width() - pad
        for text, role in self.top_right:
            x -= self._badge(pt, x, pad, text, role, right=True) + SP['1']
        x = pad
        for text, role in self.bottom_left:
            x += self._badge(pt, x, self.height() - pad, text, role, up=True) + SP['1']
        pt.end()


class FlexArt(DealArt):
    """A DealArt that takes the width it is given and keeps Steam's header
    shape (460 x 215): a tile that follows its column."""

    def __init__(self, radius: int):
        super().__init__(10, 5, radius)
        self.setMinimumSize(0, 0)
        self.setMaximumSize(16777215, 16777215)
        pol = QSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        pol.setHeightForWidth(True)
        self.setSizePolicy(pol)
        self._settle = QTimer(self)
        self._settle.setSingleShot(True)
        self._settle.setInterval(80)
        self._settle.timeout.connect(self.refresh_size)

    def heightForWidth(self, w: int) -> int:
        return int(w * 215 / 460)

    def sizeHint(self) -> QSize:
        return QSize(120, self.heightForWidth(120))

    def minimumSizeHint(self) -> QSize:
        return QSize(0, 0)

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        self._settle.start()                 # decode once a resize settles


class DealCard(QFrame):
    """One Game-db game as a store tile: art (with the discount and FitGirl
    badges), title, price and the old price, the all-time-low verdict and a
    facts line. Focusable like a GameTile — Return/Space/click does the
    primary action, the Menu key or right-click opens the link menu. Only
    https links (or the configured local Game-db) are ever opened."""
    W = 280
    activated = pyqtSignal(str)        # url (https:// or steam://)
    repack_action = pyqtSignal(str, dict, dict)   # 'get'|'get_only'|'page'|'reject', item, match
    card_action = pyqtSignal(str, dict)           # a pipeline action (pause, play…), its card

    @staticmethod
    def art_h(w: int) -> int:
        return int((w - 2) * 215 / 460)           # Steam's header.jpg

    def __init__(self, item: dict, kind: str, base: str | None, installed: set,
                 repack: dict | None = None, owned: bool = False, width: int = W):
        super().__init__()
        self.setObjectName("DealTile")
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.item, self.kind, self.base = item, kind, base
        self.repack = repack if kind in ('deal', 'upcoming') else None
        self.W = width
        self.setFixedWidth(width)
        self.primary, self.primary_label, self.links = deal_links(item, kind, base, installed)
        price = item.get('price') or {}
        best = price.get('best') or {}
        self.name = item.get('title') or f"App {item.get('appid')}"

        lay = QVBoxLayout(self)
        lay.setContentsMargins(1, 1, 1, SP['3'])
        lay.setSpacing(SP['1_5'])
        self.art = DealArt(width - 2, self.art_h(width), R['card'] - 1)
        if kind == 'free':
            self.art.top_left.append((item.get('store_label') or "Free", 'accent'))
            self.art.top_right.append(("Free", 'success'))
            ends = freebies.ends_label(item)
            if ends:
                self.art.bottom_left.append((ends, 'glass'))
        if price.get('cutPct') and kind != 'tonight':
            self.art.top_left.append((f"-{price['cutPct']}%", 'accent'))
        if self.repack:
            exact = self.repack.get('confidence') == 'exact'
            self.art.top_right.append(("FitGirl" if exact else "FitGirl?",
                                       'success' if exact else 'warning'))
            hv = hypervisor.badge(self.repack.get('hv'))
            if hv:
                # Red only where it can't run at all: Linux, with no non-HV build.
                self.art.top_right.append(
                    (hv, 'danger' if has('proton') and self.repack['hv'] == 'hv' else 'warning'))
        if owned and kind != 'tonight':
            self.art.top_right.append(("Owned", 'glass'))
        chips = gamedb.release_chips(item) if kind == 'upcoming' else []
        if kind == 'upcoming':
            when = item.get('countdown') or gamedb.release_label(item)
            if any(t == "Out now" for t, _r in chips):
                when = None                             # the chip under the title says it
            if when and when != item.get('releaseDateText'):
                self.art.bottom_left.append((when, 'glass'))
        self.art.set_url(item.get('image') if kind == 'free' else item.get('headerImage'))
        lay.addWidget(self.art, 0, Qt.AlignmentFlag.AlignHCenter)

        body = QVBoxLayout()
        body.setContentsMargins(SP['3'], SP['0_5'], SP['3'], 0)
        body.setSpacing(SP['1'])
        self.title = QLabel()
        self.title.setObjectName("NewsTitle")
        tf = QFont(FONTS.ui, -1, QFont.Weight.Medium)
        tf.setPixelSize(FS['sm'])
        self._fm = QFontMetrics(tf)
        self.title.setFixedHeight(self._fm.lineSpacing() * 2 + 2)
        self.title.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        self._set_title()
        body.addWidget(self.title)

        row = QHBoxLayout()
        row.setSpacing(SP['1_5'])
        if kind == 'tonight':
            act = label(self.primary_label, None)
            act.setStyleSheet(f"color: {P['accent']}; font-size: {FS['sm']}px; font-weight: 600;")
            row.addWidget(act)
        elif kind == 'free':
            free = label("Free", None)
            free.setStyleSheet(f"color: {P['success']}; font-size: {FS['base']}px;"
                               f" font-weight: 600;")
            row.addWidget(free)
            if item.get('worth'):
                old = label(f"<s>{html.escape(item['worth'])}</s>", "Muted")
                old.setTextFormat(Qt.TextFormat.RichText)
                row.addWidget(old, 0, Qt.AlignmentFlag.AlignBottom)
        elif kind == 'upcoming':
            # The countdown is on the art; here, the date itself.
            when = label(item.get('releaseDateText') or gamedb.release_label(item) or "TBA",
                         None)
            when.setStyleSheet(f"color: {P['accent']}; font-size: {FS['base']}px;"
                               f" font-weight: 600;")
            row.addWidget(when)
        elif price:
            cur = label(price.get('currentStr') or '', None)
            cur.setStyleSheet(f"color: {P['text']}; font-size: {FS['base']}px;"
                              f" font-weight: 600;")
            row.addWidget(cur)
            was = deal_was(price)
            if was:
                old = label(f"<s>{html.escape(was)}</s>", "Muted")
                old.setTextFormat(Qt.TextFormat.RichText)
                row.addWidget(old, 0, Qt.AlignmentFlag.AlignBottom)
        else:
            row.addWidget(label("No price yet" if not item.get('comingSoon') else
                                gamedb.release_label(item), "Muted"))
        row.addStretch()
        self.grab = self.claim = None
        self.status: dict | None = None           # the game's pipeline status (w-193)
        self.deal_card: dict | None = None        # and its pipeline card
        if kind == 'free' and self.primary:
            self.claim = QPushButton("Claim")
            self.claim.setObjectName("Chip")
            self.claim.setFocusPolicy(Qt.FocusPolicy.NoFocus)    # the card has the focus
            set_glyph_icon(self.claim, G['external'], 14, 'accent')
            self.claim.setToolTip(f"Open {item.get('store_label') or 'the store'}'s page, "
                                  "where you claim it (Nexus never claims anything)")
            self.claim.clicked.connect(self.activate)
            row.addWidget(self.claim)
        if self.repack:
            self.grab = QPushButton("Get it")
            self.grab.setObjectName("Chip")
            self.grab.setFocusPolicy(Qt.FocusPolicy.NoFocus)     # the card's menu has it too
            self._chip_glyph = 'download'
            set_glyph_icon(self.grab, G['download'], 14, 'accent')
            self.grab.setToolTip(self._get_tip())
            self.grab.clicked.connect(self._chip)
            row.addWidget(self.grab)
        body.addLayout(row)

        verdict = QHBoxLayout()
        verdict.setSpacing(SP['1_5'])
        notes = []
        if kind == 'tonight':
            reasons = item.get('reasons') or []
            if reasons:
                why = label(" · ".join(reasons), "Muted", wrap=True)
                why.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
                verdict.addWidget(why, 1)
        elif kind == 'upcoming':
            for text, role in chips:
                verdict.addWidget(_pill(text, role))
            if item.get('owned'):
                verdict.addWidget(_pill("Owned", 'accent'))
            elif price:
                text, preorder = gamedb.price_line(item)
                if text:
                    notes.append(text)
                if preorder:
                    verdict.addWidget(_pill("Pre-order", 'warning'))
        elif price:
            if price.get('preorder'):
                verdict.addWidget(_pill("Pre-order", 'warning'))
            elif price.get('atHistoricalLow'):
                verdict.addWidget(_pill("All-time low", 'success'))
            elif price.get('onSale'):
                verdict.addWidget(_pill("Near all-time low", 'success'))
            if price.get('historicalLowStr') and not (price.get('atHistoricalLow') or
                                                      price.get('preorder')):
                notes.append(f"low {price['historicalLowStr']}")
            if best.get('priceStr') and best.get('price') is not None and \
                    price.get('current') and best['price'] < price['current'] - 0.005:
                notes.append(f"{best['priceStr']} at "
                             f"{best.get('shop') or ('a keyshop' if best.get('category') == 'keyshop' else 'a shop')}")
        if item.get('inBundle'):
            verdict.addWidget(_pill("In a bundle", 'warning'))
        if notes:
            n = ElideLabel(" · ".join(notes), "Muted")
            n.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            verdict.addWidget(n, 1)
        else:
            verdict.addStretch()
        body.addLayout(verdict)

        bits = deal_meta(item)
        if kind == 'library':
            c = item.get('completion') or {}
            if c.get('state') == 'in-progress':
                bits.append((f"{int(c.get('fraction', 0) * 100)}% through", None))
        self.meta = label(meta_html(bits), "Muted")
        self.meta.setTextFormat(Qt.TextFormat.RichText)
        self.meta.setVisible(bool(bits))
        body.addWidget(self.meta)
        self.dl = label("", None)
        self.dl.setStyleSheet(f"color: {P['accent']}; font-size: {FS['xs']}px; font-weight: 600;")
        self.dl.setWordWrap(True)                 # with its ETA (w-193)
        body.addWidget(self.dl)
        self.bar = slim_bar()
        body.addWidget(self.bar)
        lay.addLayout(body)
        self.dl.setVisible(False)
        self.bar.setVisible(False)
        lay.addStretch()
        for w in self.findChildren(QLabel):
            w.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        tip = self.primary or ''
        self.setToolTip(f"{self.name}\n{self.primary_label}: {tip}" if tip else self.name)
        if kind == 'upcoming' and gamedb.is_cancelled(item):
            dim(self)

    def _set_title(self):
        self.title.setText(elide_lines(self.name, self._fm, self.W - 2 * SP['3'] - 8, 2))

    def set_width(self, w: int):
        if w == self.W:
            return
        self.W = w
        self.setFixedWidth(w)
        self.art.resize_to(w - 2, self.art_h(w))
        self._set_title()

    def _get_tip(self) -> str:
        tip = (f"Download {self.repack.get('title')} with your torrent client and install "
               "it when it's done")
        if self.repack.get('hv'):
            tip += "\n" + hypervisor.note(self.repack['hv'])
        return tip

    def _get(self):
        self.repack_action.emit('get', self.item, self.repack)

    def _chip(self):
        """Get it, or the pipeline's next step once it is on its way (Play…)."""
        chip = (self.status or {}).get('chip')
        if chip and self.deal_card is not None:
            self.card_action.emit(chip[0], self.deal_card)
        elif self.status is None:
            self._get()

    def repack_items(self) -> list[tuple]:
        """The FitGirl entries for this card's menu: (text, glyph, fn): Get
        it and its siblings, or the pipeline's actions once it is on its way."""
        if not self.repack:
            return []
        emit = self.repack_action.emit
        page = ("Open the repack page", G['external'],
                lambda: emit('page', self.item, self.repack))
        if self.status is not None:
            return action_items(self.status, self.deal_card, self.card_action.emit) + [page]
        return [("Get it", G['download'], self._get),
                ("Download only", G['download'],
                 lambda: emit('get_only', self.item, self.repack)),
                page,
                ("Not this repack", G['close'],
                 lambda: emit('reject', self.item, self.repack))]

    def set_status(self, status: dict | None, card: dict | None = None):
        """The game's way to Play (w-193), in place: the status line under
        the facts and the chip (Get it, then the pipeline's next step, hidden
        while it moves on its own). None: back to Get it."""
        if status == self.status and card == self.deal_card:
            return
        self.status, self.deal_card = status, card
        text = (status or {}).get('text') or ''
        self.dl.setText(text)
        self.dl.setVisible(bool(text))
        set_bar(self.bar, (status or {}).get('frac'))
        if self.grab is None:
            return
        primary = (status or {}).get('chip')
        label_, glyph = (primary[1], DEAL_GLYPHS.get(primary[0], 'check')) if primary \
            else ("Get it", 'download')
        if self.grab.text() != label_:
            self.grab.setText(label_)
        if glyph != self._chip_glyph:
            self._chip_glyph = glyph
            set_glyph_icon(self.grab, G.get(glyph, G['check']), 14, 'accent')
        self.grab.setToolTip(self._get_tip() if status is None else text)
        self.grab.setVisible(status is None or primary is not None)

    def activate(self):
        if self.primary:
            self.activated.emit(self.primary)

    def mousePressEvent(self, ev):
        if ev.button() == Qt.MouseButton.LeftButton:
            self.setFocus()
        super().mousePressEvent(ev)

    def mouseReleaseEvent(self, ev):
        # On release, inside: the primary action can launch a game through
        # Steam, so a press that turns into a drag (or slides off) does nothing.
        if ev.button() == Qt.MouseButton.LeftButton and self.rect().contains(
                ev.position().toPoint()):
            self.activate()
        super().mouseReleaseEvent(ev)

    def contextMenuEvent(self, ev):
        self._menu(ev.globalPos())

    def keyPressEvent(self, ev):
        if ev.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            self.activate()
        elif ev.key() == Qt.Key.Key_Menu:
            self._menu(self.mapToGlobal(QPoint(self.width() // 3, self.height() // 2)))
        else:
            super().keyPressEvent(ev)

    def _menu(self, pos):
        web = next((u for _t, u in self.links if u.startswith(('https://', 'http://'))), None)
        sheet = getattr(self.window(), 'sheet', None)
        if input_mode() == 'pad' and isinstance(sheet, ActionSheet):
            # A controller gets the sheet, never a desktop menu.
            items = self.repack_items() + [
                (text, G['external'], lambda u=url: self.activated.emit(u))
                for text, url in self.links]
            if web:
                items.append(("Copy link", G['copy'],
                              lambda: QApplication.clipboard().setText(web)))
            if items:
                sheet.choose(self.name, items)
            return
        m = QMenu(self)
        repack = self.repack_items()
        for text, _glyph, fn in repack:
            m.addAction(text, fn)
        if repack:
            m.addSeparator()
        for text, url in self.links:
            m.addAction(text, lambda u=url: self.activated.emit(u))
        if web:
            m.addSeparator()
            m.addAction("Copy link", lambda: QApplication.clipboard().setText(web))
        if not m.isEmpty():
            m.exec(pos)
        m.deleteLater()


# The home and the search live in their own modules (w-146); they need
# DealCard and friends from above, so they are imported here.
from . import deals_catalogue as DC, deals_free as DF, deals_home as DH  # noqa: E402
from . import deal_spotlight as DS  # noqa: E402
from .deal_spotlight import DealSpotlight  # noqa: E402,F401  (win_controller, tests)


class DealsPage(DF.FreeMixin, DH.HomeMixin, DC.SearchMixin, QWidget):
    """Game-db in Nexus, as a storefront (w-146): For you picks, jump chips
    and four shelves beside a price-watch rail (deals_home); See all opens
    the grid of store tiles — deals (sortable, FitGirl matches marked),
    upcoming releases by month, tonight's backlog picks; the search also
    looks through FitGirl's catalogue (deals_catalogue). Game-db data comes
    from one cached `nexus-cli --gamedb --json` call; nothing is fetched
    until the page (or the Library's background warm-up) asks."""
    toast = pyqtSignal(str, str)
    counts = pyqtSignal(int)
    open_settings = pyqtSignal()
    repack = pyqtSignal(str, dict, dict)      # a FitGirl action on a wishlist game
    deal_action = pyqtSignal(str, dict)       # a pipeline action from a deal surface (w-193)
    PENDING_S = 60                            # "Starting…" with no card yet, at most
    MAX_CARDS = 200                           # building more stalls every keystroke
    SECTIONS = (('deals', "Deals"), ('upcoming', "Upcoming"), ('backlog', "Backlog"),
                ('free', "Free"))
    DEAL_FILTERS = (('sale', "On sale"), ('atl', "All-time low"), ('fitgirl', "On FitGirl"),
                    ('all', "All wishlist"))
    SORTS = (('best', "Best deal"), ('discount', "Biggest discount"), ('price', "Lowest price"),
             ('reviews', "Best reviewed"), ('added', "Recently added"), ('name', "Name"))
    BUDGETS = (('lt1h', "Under an hour"), ('1to3', "1–3 hours"), ('3plus', "3+ hours"),
               ('long', "Long session"))
    SPOTLIGHT = 5                     # deals the spotlight steps through
    MIN_TILE, GAP = 250, SP['3']

    loaded = pyqtSignal()

    def __init__(self, prefs=None):
        super().__init__()
        self.prefs = prefs
        self.res: dict = {}
        self._index: dict = {}                # pipeline.deal_index of the last poll (w-193)
        self._library: set = set()            # the appids in the library, as text
        self._pending: dict = {}              # key -> (hash or None, monotonic): Starting…
        self._dl_sig = None
        self._shown: set = set()              # the keys deal surfaces showed (busy())
        st = getattr(prefs, 'deals_state', None) or {}
        self._section = st.get('section') if st.get('section') in dict(self.SECTIONS) else 'deals'
        self._filter = st.get('filter') if st.get('filter') in dict(self.DEAL_FILTERS) else 'sale'
        self._sort = st.get('sort') if st.get('sort') in dict(self.SORTS) else 'best'
        self._budget = st.get('budget') if st.get('budget') in dict(self.BUDGETS) else '1to3'
        self._hide_owned = st.get('hide_owned') is True
        self._init_free(st)
        self._view = 'grid' if st.get('view') == 'grid' else 'home'    # 'results' never kept
        self._query = ''
        self._taste: list = []
        self._loaded = self._busy = False
        self._cards: list[DealCard] = []
        self._grids: list[QGridLayout] = []
        self._cols = 0
        outer = QVBoxLayout(self)
        outer.setContentsMargins(SP['5'], SP['4'], SP['5'], 0)
        outer.setSpacing(SP['2'])
        head = QHBoxLayout()
        head.setSpacing(SP['2'])
        self.back_btn = QPushButton("Deals")
        self.back_btn.setObjectName("Ghost")
        set_glyph_icon(self.back_btn, G['chevron_left'], 14)
        self.back_btn.clicked.connect(self.back)
        self.back_btn.hide()
        head.addWidget(self.back_btn)
        self.title = label("Deals", "PageTitle")
        head.addWidget(self.title)
        self.tag_count = label("", "SoftTagAccent")
        self.status = label("", "SoftTag")
        for t in (self.tag_count, self.status):
            t.setFixedHeight(SOFT_TAG_H)
            t.hide()
            head.addWidget(t)
        self.itad_link = QPushButton("Lows via IsThereAnyDeal")     # w-256: ITAD asks for a link
        self.itad_link.setObjectName("LaunchLinkMuted")
        self.itad_link.setFlat(True)
        self.itad_link.setToolTip(localdeals.ITAD_SITE)
        self.itad_link.clicked.connect(lambda: self._open(localdeals.ITAD_SITE))
        self.itad_link.hide()
        head.addWidget(self.itad_link)
        head.addStretch()
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search your wishlist")
        self.search.setClearButtonEnabled(True)
        self.search.setFixedHeight(DC.SEARCH_H)
        self.search.setMaximumWidth(DC.SEARCH_W)
        self.search.textChanged.connect(self._searched)
        self.search.installEventFilter(self)
        self.search.nav_jump = self.search_jump
        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(150)
        self._search_timer.timeout.connect(self._search_now)
        self._art_settle = QTimer(self)
        self._art_settle.setSingleShot(True)
        self._art_settle.setInterval(150)
        self._art_settle.timeout.connect(self._settle_art)
        head.addWidget(self.search, 1)
        self.scope = DC.ScopeChip(st.get('scope') or 'all')
        self.scope.hide()
        head.addWidget(self.scope)
        self.owned_chip = QPushButton("Hide owned")
        self.owned_chip.setObjectName("Chip")
        self.owned_chip.setCheckable(True)
        self.owned_chip.setChecked(self._hide_owned)
        self.owned_chip.setToolTip("Hide wishlist games you already have: in your Steam "
                                   "library, installed, or installed from a repack")
        self.owned_chip.toggled.connect(self._owned_toggled)
        head.addWidget(self.owned_chip)
        self.btn_refresh = icon_button(G['refresh'], "Refresh (bypasses the cache)", 32)
        self.btn_refresh.clicked.connect(lambda: self.refresh(force=True))
        head.addWidget(self.btn_refresh)
        self.btn_more = icon_button(G['more'], "More", 32)
        self.btn_more.clicked.connect(self._more_menu)
        head.addWidget(self.btn_more)
        self.watch_btn = QPushButton("Price watch")
        self.watch_btn.setObjectName("Chip")
        set_glyph_icon(self.watch_btn, G['deals'], 14)
        self.watch_btn.clicked.connect(self._open_watch)
        self.watch_btn.hide()
        head.addWidget(self.watch_btn)
        outer.addLayout(head)
        self.banner = label("", "Banner", wrap=True)
        self.banner.setContentsMargins(SP['3'], SP['2'], SP['3'], SP['2'])
        self.banner.setVisible(False)
        outer.addWidget(self.banner)
        # Deals · Upcoming · Backlog ride in the top bar (the window mounts them).
        self.tabs = QWidget()
        tl = QHBoxLayout(self.tabs)
        tl.setContentsMargins(0, 0, 0, 0)
        self.seg = SegmentedControl('underline', 36)
        for key, text in self.SECTIONS:
            self.seg.add(key, text)
        self.seg.set_current(self._section, animate=False)
        self.seg.changed.connect(lambda k: self._pick('_section', k))
        tl.addWidget(self.seg)
        tl.addStretch()

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        host = QWidget()
        body = QVBoxLayout(host)
        body.setContentsMargins(0, 0, SP['2'], SP['4'])
        body.setSpacing(SP['3'])
        self.home = DH.DealsHome()
        self.home.see_all.connect(self.see_all)
        self.home.right = self.rail_for
        body.addWidget(self.home)
        self.results = DC.ResultsView()
        self.results.hide()
        body.addWidget(self.results)
        self.bar_host = QWidget()
        bar = QHBoxLayout(self.bar_host)
        bar.setContentsMargins(0, SP['1'], 0, 0)
        bar.setSpacing(SP['2'])
        self.sub_host = QWidget()
        self.sub = QHBoxLayout(self.sub_host)
        self.sub.setContentsMargins(0, 0, 0, 0)
        self.sub.setSpacing(SP['1_5'])
        bar.addWidget(self.sub_host, 1)
        self.sort = QComboBox()
        for key, text in self.SORTS:
            self.sort.addItem(f"Sort: {text}", key)
        self.sort.setCurrentIndex(max(0, self.sort.findData(self._sort)))
        self.sort.activated.connect(lambda _i: self._pick('_sort', self.sort.currentData()))
        bar.addWidget(self.sort)
        body.addWidget(self.bar_host)
        self.summary = label("", "Muted", wrap=True)
        body.addWidget(self.summary)
        self.list = QVBoxLayout()
        self.list.setContentsMargins(0, 0, 0, 0)
        self.list.setSpacing(SP['3'])
        body.addLayout(self.list)
        body.addWidget(self.attribution, 0, Qt.AlignmentFlag.AlignLeft)
        body.addWidget(self.connect_line)
        body.addStretch()
        self.scroll.setWidget(host)
        # Columns follow the viewport, not the page: a page filled while hidden
        # gets its real viewport width only when first shown, with no resize of
        # its own.
        self.scroll.viewport().installEventFilter(self)
        row = QHBoxLayout()
        row.setSpacing(SP['4'])
        row.addWidget(self.scroll, 1)
        self.rail = DH.PriceWatchRail()
        for sig, fn in ((self.rail.open_deal, self._open_deal),
                        (self.rail.open_title, self.open_results),
                        (self.rail.see_newest, self._see_newest),
                        (self.rail.see_upcoming, self._see_upcoming)):
            sig.connect(fn)
        self.rail.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Maximum)
        rail_scroll = QScrollArea()
        rail_scroll.setObjectName("RailScroll")
        rail_scroll.setWidget(self.rail)
        rail_scroll.setWidgetResizable(True)
        rail_scroll.setAlignment(Qt.AlignmentFlag.AlignTop)
        rail_scroll.setFrameShape(QFrame.Shape.NoFrame)
        rail_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        rail_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        rail_scroll.setFixedWidth(DH.RAIL_W)
        self.rail_scroll = rail_scroll
        rail_scroll.hide()
        row.addWidget(rail_scroll, 0)
        outer.addLayout(row, 1)
        self._folded = False
        self.suggest = DC.Suggestions(self)
        self.suggest.picked.connect(self._suggested)
        self.home.activated.connect(self._open)
        self.home.repack.connect(self.repack)
        self.results.back.connect(self.back)
        self.results.repack.connect(self.repack)
        self.results.card_action.connect(self.deal_action)
        self.results.expand.connect(self._expand_row)
        self.results.changed.connect(self._fill_results)
        self.scope.changed.connect(self._scope_changed)
        self._fill_tabs()

    # ---- data ----
    def refresh(self, force=False):
        self.refresh_free(force)
        if not self._gamedb or self._busy or (self._loaded and not force):
            return
        self._busy = True
        self.btn_refresh.setEnabled(False)
        if not self._loaded:
            self.status.setText("Loading…")

        def done(data, err):
            self._busy = False
            try:
                self.btn_refresh.setEnabled(True)
            except RuntimeError:
                return
            failed = {'kind': 'net', 'message': err}
            if data is not None:
                self.res = data
            elif self._data():                 # keep what's on screen, under the banner
                self.res = {**self.res, 'error': failed}
            else:
                self.res = {'configured': True, 'error': failed}
            self._loaded = data is not None or bool(self._data())
            self._render()
            self.loaded.emit()
        cli_json(['--gamedb', '--json'] + (['--refresh'] if force else []), done, 90000)

    @property
    def error(self) -> str:
        """Why there's nothing to show ('' while loading or when there is)."""
        if self._busy or self._data():
            return ''
        e = self.res.get('error')
        return (e.get('message') or e.get('kind') or 'error') if isinstance(e, dict) else ''

    def retry(self):
        self.res = {}
        self.refresh(force=True)

    def _data(self) -> dict:
        return self.res.get('summary') or {}

    def _base(self):
        return self.res.get('url')

    def _owned(self) -> set:
        return {int(a) for a in (self.res.get('owned_appids') or [])
                + (self.res.get('installed_appids') or []) if str(a).isdigit()}

    def _open_site(self):
        base = self._base() or gamedb.settings()['url']
        if not base:
            self.toast.emit("Add your Game-db address in Settings → Game-db first.", 'info')
            return
        self._open(base + ('/' if self.res.get('summary') else '/account'))

    def _open(self, url):
        if url.startswith('steam://'):
            CliQuery(['--open-url', url], lambda out, err: out is None and self.toast.emit(
                f"Couldn't open Steam: {err}", 'error'))
        elif gamedb.safe_url(url, self._base()):
            QDesktopServices.openUrl(QUrl(url))      # browser; nothing rendered here

    def _save_state(self):
        if self.prefs is None:
            return
        # view and scope are new (w-146), services and free_seen (w-191): older
        # builds ignore them. With Game-db off the section you had is kept.
        if self._gamedb:
            self._remembered = self._section
        self.prefs.deals_state = {'section': self._remembered, 'filter': self._filter,
                                  'sort': self._sort, 'budget': self._budget,
                                  'hide_owned': self._hide_owned,
                                  'view': 'grid' if self._view == 'grid' else 'home',
                                  'scope': self.scope.scope(),
                                  'services': list(self._services),
                                  'free_seen': list(self._free_seen)}
        self.prefs.save()

    # ---- rendering ----
    def _render(self):
        self._fill_tabs()
        self._fill()
        self.emit_counts()

    def _sync_banner(self):
        """Game-db's error (and the age of what is shown), or on Free the
        giveaways'."""
        r = self.res
        if self._section == 'free':
            text = self._free_banner()
        else:
            err = r.get('error') or {}
            text = ''
            if r.get('configured', False) and err:
                ago = fmt_ago(r.get('fetched_at'))
                when = ((f" — showing data from {ago}" if ago else " — showing the last data")
                        if r.get('summary') else '')
                text = html.escape(err.get('message', 'unknown error')) + when
        self.banner.setText(text)
        self.banner.setVisible(bool(text))

    def _sync_tags(self):
        """The soft tags by the title: "9 on sale" and the sync age, or in
        the results "9 for “x”" and the FitGirl list's age."""
        d, view = self._data(), self.view()
        if self._section == 'free':
            count, sync = self._free_tags()
        elif view == 'results':
            cat = self.catalogue or {}
            q = self.search.text().strip()
            n = self.results.total
            count = f"{n} for “{q}”" if q else f"{n} games"
            ago = fmt_ago(cat.get('synced_at'))
            sync = f"FitGirl list updated {ago}" if ago else ''
        elif d:
            on = (d.get('radar') or {}).get('onSaleCount')
            count = f"{on} on sale" if on and self._section == 'deals' else ''
            sync = f"synced {fmt_ago(self.res.get('fetched_at'))} · region {d.get('region', '?')}"
            if self.res.get('source') == 'steam':      # w-256: no Game-db behind it
                sync += " · from your Steam wishlist"
                part = self.res.get('partial')
                if isinstance(part, dict):
                    sync += f" · {part.get('loaded')} of {part.get('total')} loaded"
                    sync += " · Refresh for the rest"
        else:
            count, sync = '', ("Loading…" if self._busy else '')
        self.tag_count.setText(count)
        self.tag_count.setVisible(bool(count))
        self.status.setText(sync)
        self.status.setVisible(bool(sync))
        self.itad_link.setVisible(bool(sync) and view != 'results' and self._section != 'free'
                                  and self.res.get('source') == 'steam'
                                  and bool(self.res.get('itad')))

    def _chip(self, lay, text, checked, fn):
        c = QPushButton(text)
        c.setObjectName("Chip")
        c.setCheckable(True)
        c.setChecked(checked)
        c.clicked.connect(fn)
        lay.addWidget(c)
        return c

    def _filtered(self, key: str) -> list[dict]:
        """The wishlist under one deal filter (before search / hide owned);
        a shelf's key (See all) gives that shelf's games."""
        items = self._data().get('wishlist') or []
        if key == 'sale':
            return [g for g in items if (g.get('price') or {}).get('onSale')]
        if key == 'atl':
            return [g for g in items if (g.get('price') or {}).get('atHistoricalLow')]
        if key == 'fitgirl':
            return [g for g in items if str(g.get('appid')) in self.repacks()]
        if key in self.SHELF_FILTERS:
            cur = self._data().get('currency') or ''
            return [g for g in items if deal_model.in_shelf(g, key, cur)]
        return list(items)

    def view(self) -> str:
        """'home' (For you and shelves), 'grid' (See all, and Upcoming and
        Backlog) or 'results' (the FitGirl search)."""
        return self._view if self._section == 'deals' else 'grid'

    def _fill_tabs(self):
        d = self._data()
        has = bool(self.res.get('summary'))
        view = self.view()
        free = self._section == 'free'
        n = {'deals': (d.get('radar') or {}).get('onSaleCount'),
             'upcoming': len(gamedb.upcoming(d)) or None,
             'free': len(self.free_items()) or None}
        for key, _text in self.SECTIONS:
            self.seg.set_badge(key, str(n[key]) if n.get(key) else '')
        self.seg.set_current(self._section, animate=False)
        clear_layout(self.sub)
        if self._section == 'deals':
            shelf = dict((k, t) for k, t, _s in deal_model.SHELVES)
            for key, text in self.DEAL_FILTERS + tuple(
                    (k, shelf[k]) for k in self.SHELF_FILTERS if k == self._filter):
                if key == 'fitgirl' and not self._repacks_on:
                    continue
                count = len(self._filtered(key)) if has else 0
                self._chip(self.sub, f"{text}  {count}" if count else text,
                           key == self._filter,
                           lambda _=False, k=key: self._pick('_filter', k))
        elif self._section == 'backlog':
            for key, text in self.BUDGETS:
                self._chip(self.sub, text, key == self._budget,
                           lambda _=False, k=key: self._pick('_budget', k))
        elif free:
            self._free_chips(self.sub)
        self.sub.addStretch()
        grid = view == 'grid'
        self.sub_host.setVisible(free or (has and self._section in ('deals', 'backlog')))
        self.bar_host.setVisible(free or (has and grid and self._section != 'upcoming'))
        self.summary.setVisible(grid)
        self.sort.setVisible(self._section == 'deals')
        self.owned_chip.setVisible(has and self._section in ('deals', 'upcoming')
                                   and view != 'results')
        self.search.setVisible(has and not free)
        self.attribution.setVisible(free)
        self.connect_line.setVisible(free and not self._gamedb)
        self._sync_banner()
        self.home.setVisible(has and view == 'home' and not free)
        self.results.setVisible(view == 'results')
        self.back_btn.setVisible(self._section == 'deals' and view != 'home')
        self.title.setText("FitGirl results" if view == 'results' else "Deals")
        fitgirl = self._repacks_on and self.catalogue is not None
        self.scope.setVisible(has and fitgirl and self._section == 'deals')
        self.search.setPlaceholderText("Search by title" if self._catalogue_scope()
                                       else "Search your wishlist")
        self._sync_tags()
        self._sync_rail()

    def section(self) -> str:
        return self._section

    def show_section(self, key: str):
        """Switch section without moving focus (for go('upcoming'))."""
        if key in dict(self.SECTIONS) and key != self._section:
            self._section = key
            self._fill_tabs()
            self._fill()

    def see_all(self, key: str):
        """A shelf's See all (or the FitGirl toast's Show): today's grid
        with that filter; the sort and the chips stay as they were."""
        self._section, self._view = 'deals', 'grid'
        self._filter = key if key in dict(self.DEAL_FILTERS) or key in self.SHELF_FILTERS \
            else 'sale'
        self._save_state()
        self._fill_tabs()
        self._fill()
        self.scroll.verticalScrollBar().setValue(0)

    def back(self) -> bool:
        """‹ Deals (or B): the results or a See all grid back to the home."""
        if self._section != 'deals' or self._view == 'home':
            return False
        inside = self.isAncestorOf(QApplication.focusWidget())
        was = self._view
        self._view = self._before if was == 'results' and self._before != 'results' else 'home'
        self._before = 'home'
        if was == 'results':
            self.search.blockSignals(True)
            self.search.clear()
            self.search.blockSignals(False)
            self._query = ''
        self._save_state()
        self._fill_tabs()
        self._fill()
        if inside:
            cards = self.home.all_cards() if self._view == 'home' else self._cards
            focus_and_reveal(cards[0] if cards else self.search)
        return True

    def set_taste(self, taste: list):
        """What you play, for For you: [(genre, weight, top title)] (the
        window builds it from the facts index and play time)."""
        taste = list(taste or [])
        if taste != self._taste:
            self._taste = taste
            if self._data() and self.view() == 'home':
                self._fill()

    def _pick(self, attr, key):
        if getattr(self, attr) == key and attr != '_section':
            return
        if attr == '_section' and key == self._section == 'deals':
            self._view = 'home'                   # the Deals tab again: back home
        setattr(self, attr, key)
        self._save_state()
        self._fill_tabs()
        self._fill()
        if attr in ('_filter', '_budget'):
            for i in range(self.sub.count()):
                w = self.sub.itemAt(i).widget()
                if isinstance(w, QPushButton) and w.isChecked():
                    w.setFocus()

    def _owned_toggled(self, on):
        self._hide_owned = on
        self._save_state()
        self._fill()

    def _searched(self, text):
        self._query = text.strip().casefold()
        self._search_timer.start()

    def _empty_state(self):
        box = QFrame()
        box.setObjectName("Card")
        lay = QVBoxLayout(box)
        lay.setContentsMargins(SP['5'], SP['5'], SP['5'], SP['5'])
        lay.setSpacing(SP['2'])
        t = label("Connect Game-db", None)
        t.setStyleSheet(f"color: {P['text']}; font-size: {FS['sm']}px; font-weight: 500;")
        lay.addWidget(t)
        url = self._base() or gamedb.settings()['url']
        lay.addWidget(label(
            "See deals on your Steam wishlist, upcoming releases and what to play tonight. "
            + (f"Create a desktop app token on {url}/account, then paste it into "
               "Settings → Game-db." if url else
               "Add your Game-db server's address and a desktop app token in "
               "Settings → Game-db."), "Muted", wrap=True))
        row = QHBoxLayout()
        site = QPushButton("Create a token…")
        site.clicked.connect(lambda: self._open(url + '/account'))
        site.setVisible(bool(url))
        go = QPushButton("Open Settings")
        go.setObjectName("Primary")
        go.clicked.connect(self.open_settings.emit)
        row.addWidget(go)
        row.addWidget(site)
        row.addStretch()
        lay.addLayout(row)
        return box

    def _groups(self, d: dict) -> tuple[list[tuple[str, list]], str, str]:
        """([(heading or '', items)], tile kind, empty-state text) for the
        current section, filter, sort, search and owned setting."""
        owned = self._owned()
        q = self._query

        def keep(g):
            if q and q not in (g.get('title') or '').casefold():
                return False
            return not (self._hide_owned and (g.get('appid') in owned or g.get('owned')))
        if self._section == 'deals':
            items = [g for g in self._filtered(self._filter) if keep(g)]
            items.sort(key=deal_sort_key(self._sort))
            empty = ("Your wishlist is empty." if self._filter == 'all' else
                     "No wishlist game has a FitGirl repack yet." if self._filter == 'fitgirl'
                     else "Nothing on sale right now.")
            return [('', items)], 'deal', ("Nothing matches your search." if q else empty)
        if self._section == 'upcoming':
            groups: dict[str, list] = {}
            for g in gamedb.upcoming(d):
                if keep(g):
                    groups.setdefault(self._month(g), []).append(g)
            return (list(groups.items()), 'upcoming',
                    "Nothing matches your search." if q else
                    "No upcoming releases on your wishlist.")
        items = [g for g in (d.get('tonight') or {}).get(self._budget) or [] if keep(g)]
        return [('', items)], 'tonight', "No picks for this time budget."

    @staticmethod
    def _month(g: dict) -> str:
        """"October 2026" from the release date; "Later" without one."""
        try:
            when = datetime.fromisoformat(str(g.get('releaseDate') or '').replace('Z', '+00:00'))
        except ValueError:
            return "Later"
        now = datetime.now()
        if (when.year, when.month) == (now.year, now.month):
            return "This month"
        return when.strftime("%B %Y")

    def _pooled(self) -> dict:
        """Cards built for the current data, by _card_key, kept across fills
        along with their group grids (self._hosts, by heading): a search
        keystroke or filter change re-places them instead of rebuilding up to
        MAX_CARDS tiles. Cards stay in their grid's host, hidden when unused —
        reparenting a styled widget costs nearly as much as building it."""
        if getattr(self, '_pool_res', None) is not self.res:
            for card in getattr(self, '_pool', {}).values():
                card.deleteLater()
            for host, _grid in getattr(self, '_hosts', {}).values():
                host.deleteLater()
            self._pool, self._hosts, self._pool_res = {}, {}, self.res
        return self._pool

    def _host(self, heading) -> QGridLayout:
        if heading not in self._hosts:
            host = QWidget()
            grid = QGridLayout(host)
            grid.setContentsMargins(0, 0, 0, 0)
            grid.setSpacing(self.GAP)
            grid.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
            self._hosts[heading] = (host, grid)
        host, grid = self._hosts[heading]
        self.list.addWidget(host)
        host.show()
        grid._cards = []
        return grid

    def _clear_list(self):
        """Empty self.list, keeping the pooled grid hosts (and their cards)."""
        keep = {id(host) for host, _g in self._hosts.values()}
        for host, grid in self._hosts.values():
            for card in getattr(grid, '_cards', []):
                grid.removeWidget(card)
                card.hide()
        while self.list.count():
            item = self.list.takeAt(0)
            w = item.widget()
            if w is not None and id(w) in keep:
                w.hide()
            elif w is not None:
                w.hide()
                w.deleteLater()
            elif item.layout() is not None:
                clear_layout(item.layout())

    @staticmethod
    def _card_key(g, kind, base, installed, repack, owned) -> tuple:
        # id(g) is stable while self.res (which holds g) is: the pool is
        # dropped whenever self.res is replaced.
        return (id(g), kind, base, g.get('appid') in installed, repr(repack), owned)

    def _fill(self):
        self._filling = True
        try:
            self._fill_now()
        finally:
            self._filling = False

    def _fill_now(self):
        pool = self._pooled()
        self._clear_list()
        self._cards, self._grids = [], []
        self._cols = 0
        self.summary.setText("")
        if self._section == 'free':
            self._fill_free()
            return
        r = self.res
        d = self._data()
        if r and not r.get('configured'):
            self.list.addWidget(self._empty_state())
            return
        if not d:
            if r:
                self.list.addWidget(EmptyState(G['deals'], "Nothing to show yet"))
            return
        if self.view() == 'home':
            self._fill_home()
            return
        if self.view() == 'results':
            self._fill_results()
            return
        installed = set(r.get('installed_appids') or [])
        owned = self._owned()
        base = self._base()
        repacks = self.repacks()
        groups, kind, empty = self._groups(d)
        total = sum(len(items) for _h, items in groups)
        if self._section == 'deals':
            cur = d.get('currency') or ''
            radar = d.get('radar') or {}
            bits = [f"{total} game{'s' if total != 1 else ''}"]
            if self._filter == 'sale' and radar.get('totalNow'):
                bits.append(f"{radar['totalNow']:.2f} {cur} for all of them")
            self.summary.setText(" · ".join(bits))
        elif self._section == 'upcoming':
            self.summary.setText(f"{total} unreleased games, soonest first")
        else:
            self.summary.setText("Tonight's picks from your owned games — the same three "
                                 "all day, chosen by Game-db")
        shown = 0
        for heading, items in groups:
            if shown >= self.MAX_CARDS:
                break
            if heading:
                h = label(heading, "SectionTitle")
                h.setStyleSheet(f"color: {P['text']}; font-size: {FS['base']}px;"
                                f" font-weight: 600;")
                self.list.addWidget(h)
            grid = self._host(heading)
            for g in items[:self.MAX_CARDS - shown]:
                repack, own = repacks.get(str(g.get('appid'))), g.get('appid') in owned
                key = self._card_key(g, kind, base, installed, repack, own)
                card = pool.get(key)
                if card is None:
                    card = pool[key] = DealCard(g, kind, base, installed, repack, own,
                                                self._tile_w())
                    card.activated.connect(self._open)
                    card.repack_action.connect(self.repack)
                    card.card_action.connect(self.deal_action)
                card.set_status(*self.status_for(*self._keys_of(card)))
                self._cards.append(card)
                grid._cards.append(card)
            shown += len(grid._cards)
            self._grids.append(grid)
        self._place()
        if total > shown:
            self.list.addWidget(label(f"Showing the first {shown} of {total}. Search or "
                                      f"filter to find the rest.", "Muted", wrap=True))
        if not total:
            self.list.addWidget(EmptyState(G['deals'], empty))

    # Columns fill the row: as many MIN_TILE-wide tiles as fit, then
    # stretched to share the width evenly.
    def _avail(self) -> int:
        vp = self.scroll.viewport().width() if hasattr(self, 'scroll') else self.width()
        return max(self.MIN_TILE, vp - SP['2'])

    def _columns(self) -> int:
        return max(1, (self._avail() + self.GAP) // (self.MIN_TILE + self.GAP))

    def _tile_w(self) -> int:
        cols = self._columns()
        return (self._avail() - self.GAP * (cols - 1)) // cols

    def _place(self):
        if self.view() == 'home':
            if self.home.place(self._avail()):
                self._art_settle.start()
            return
        cols, w = self._columns(), self._tile_w()
        if any(card.W != w for card in self._cards):
            for card in self._cards:
                card.set_width(w)
            self._art_settle.start()               # re-decode art once resizing stops
        if cols == self._cols:
            return
        self._cols = cols
        for grid in self._grids:
            for card in grid._cards:
                grid.removeWidget(card)
            for i, card in enumerate(grid._cards):
                grid.addWidget(card, i // cols, i % cols)
                card.show()                        # a pooled card was hidden

    def _settle_art(self):
        for card in self._cards + self.home.all_cards():
            try:
                card.art.refresh_size()
            except RuntimeError:
                pass

    def eventFilter(self, obj, ev):
        if obj is getattr(self, 'search', None):
            return self._search_event(ev) or super().eventFilter(obj, ev)
        if ev.type() == QEvent.Type.Resize and hasattr(self, 'rail_scroll'):
            try:
                self._sync_rail()
                if self._cards or self.view() == 'home':
                    self._place()
            except RuntimeError:
                pass
        return super().eventFilter(obj, ev)

    _repacks_on = True                  # Settings > Repack features

    def set_repacks(self, on: bool):
        """Off: no FitGirl matches, badges or filter."""
        if on == self._repacks_on:
            return
        self._repacks_on = on
        if not on and self._filter == 'fitgirl':
            self._filter = 'sale'
        if not on and self._view == 'results':
            self._view = 'home'
        if not on:
            self.suggest.close()
        if self.res:
            self._render()

    def repacks(self) -> dict:
        """{appid (str): FitGirl match} for the wishlist ({} with repack features off)."""
        return (self.res.get('repacks') or {}) if self._repacks_on else {}

    def forget_repack(self, appid: str):
        """A match was wrong: drop it here too (the CLI remembers)."""
        if self.repacks().pop(str(appid), None) is not None:
            self._fill_tabs()
            self._fill()

    # ---- w-193: each deal surface follows its game from Get it to Play ----
    @staticmethod
    def _keys_of(card) -> tuple[list[str], str | None]:
        """A deal card's index keys (its appid, then its repack's slug) and
        its appid as text (for In your library)."""
        appid = card.item.get('appid')
        keys = [f"appid:{appid}"] if appid is not None else []
        if card.repack and card.repack.get('slug'):
            keys.append(f"slug:{card.repack['slug']}")
        return keys, (str(appid) if appid is not None else None)

    has_log = None              # the window's (card -> bool): its install left a log

    def status_for(self, keys: list[str], appid: str | None = None) -> tuple:
        """(status, pipeline card) for a surface: Starting… after a Get it
        (even over an old Ready or failed card of the same game), else its
        card's status, else In your library, else (None, None). The keys
        asked count for busy()."""
        self._shown.update(keys)
        card = next((self._index[k] for k in keys if k in self._index), None)
        pend = next((self._pending[k] for k in keys if k in self._pending), None)
        if pend is not None and (card is None or (card.get('state') in ('ready', 'failed')
                                                  and card.get('hash') != pend[0])):
            return STARTING, None
        if card is not None:
            return deal_status(card, bool(self.has_log and self.has_log(card))), card
        if appid is not None and appid in self._library:
            return IN_LIBRARY, None
        return None, None

    def set_downloads(self, cards: list[dict], library_appids=()):
        """The pipeline's cards (`--torrents --all` → pipeline) and the
        appids in the library, onto every deal surface, in place."""
        now = time.monotonic()
        index = pipeline.deal_index(cards)
        for k, (h, at) in list(self._pending.items()):
            c = index.get(k)
            if (h and f"hash:{h}" in index) or now - at > self.PENDING_S or (
                    c is not None and c.get('state') not in ('ready', 'failed')):
                del self._pending[k]
        self._index = index
        self._library = {str(a) for a in library_appids or () if a is not None}
        sig = (repr(cards), sorted(self._library), sorted(self._pending))
        if sig == self._dl_sig:
            return
        self._dl_sig = sig
        self._apply_statuses()

    def mark_pending(self, key: str, h: str | None = None):
        """Get it was pressed ('slug:S'): Starting… until the poll brings
        its card (`h`: the hash --repack-grab answered)."""
        self._pending[key] = (h, time.monotonic())
        self._dl_sig = None
        self._apply_statuses()

    def clear_pending(self, key: str):
        if self._pending.pop(key, None) is not None:
            self._dl_sig = None
            self._apply_statuses()

    def busy(self) -> bool:
        """A Get it is starting, or a game a deal surface shows is on its
        way: poll fast. Downloads no deal shows don't count."""
        return bool(self._pending) or any(
            deal_moving(self._index[k]) for k in self._shown if k in self._index)

    def _apply_statuses(self):
        self._shown = set()                 # status_for fills it again
        for card in getattr(self, '_cards', []) + self.home.all_cards():
            try:
                card.set_status(*self.status_for(*self._keys_of(card)))
            except RuntimeError:
                pass
        self.results.set_statuses(self.status_for)


# Siblings, imported last: they import this module too, and every use
# below is inside a function, so the cycle resolves at call time.
from .actions import ActionSheet  # noqa: E402
from .downloads import deal_moving, deal_status, IN_LIBRARY, STARTING  # noqa: E402
from .art import ART, ArtCache, follow_screen  # noqa: E402
from .details import ElideLabel  # noqa: E402
from .gameinfo import TIER_COLORS  # noqa: E402
from .input import focus_and_reveal, input_mode  # noqa: E402
from .jobs import cli_json, CliQuery  # noqa: E402
from .newspage import elide_lines  # noqa: E402
from .widgets import (clear_layout, EmptyState, icon_button, label, SegmentedControl,
    set_glyph_icon)  # noqa: E402
DH.late_imports()
DC.late_imports()
DF.late_imports()
DS.late_imports()
