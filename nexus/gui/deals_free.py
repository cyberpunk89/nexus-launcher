"""Deals > Free (w-191): the free games to claim right now, from `nexus-cli
--freebies --json` (GamerPower; no Game-db needed). The page never fetches:
the CLI does, with its own cache and a stale fallback, and the list is shown
under My services chips (Epic, Steam, GOG, itch.io, DRM-free) saved in
deals_state. Claim opens the store's page; Nexus never claims anything."""

import html
import time

from PyQt6.QtWidgets import QHBoxLayout, QPushButton, QWidget

from nexus import freebies

from .fmt import fmt_ago
from .theme import SP

EMPTY = "No free games on your services right now"
SIDE = ('deals', 'upcoming', 'backlog')          # the sections that need Game-db


class FreeMixin:
    """The Free section of DealsPage (and the Game-db gate around it)."""
    free_res: dict = {}                  # the last --freebies reply ({} = none yet)
    _free_busy = _free_loaded = False
    _gamedb = True                       # Deals has data (Game-db's or the Steam wishlist's)
    _backlog = True                      # ... and Backlog shows too: only Game-db has it
    _services: list = list(freebies.SERVICES)
    _free_seen: list = []                # giveaway ids already looked at (the badge)
    _remembered = 'deals'                # the section to come back to when Game-db is off

    def _init_free(self, st: dict):
        saved = st.get('services')
        self._services = ([s for s in freebies.SERVICES if s in saved]
                          if isinstance(saved, list) else list(freebies.SERVICES))
        seen = st.get('free_seen')
        self._free_seen = [i for i in seen if isinstance(i, int)] if isinstance(seen, list) else []
        self._remembered = self._section
        self.free_res = {}
        self.attribution = QPushButton("Giveaways via GamerPower.com")
        self.attribution.setObjectName("LaunchLinkMuted")
        self.attribution.setFlat(True)
        self.attribution.setToolTip(freebies.SITE)
        self.attribution.clicked.connect(lambda: self._open(freebies.SITE))
        self.connect_line = QWidget()
        row = QHBoxLayout(self.connect_line)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(SP['1'])
        row.addWidget(label("Wishlist deals and upcoming releases need Game-db or a Steam account "
                            "on this PC; the backlog needs Game-db.",
                            "Muted"))
        self.connect_btn = QPushButton("Connect")
        self.connect_btn.setObjectName("LaunchLink")
        self.connect_btn.clicked.connect(self.open_settings.emit)
        row.addWidget(self.connect_btn)
        row.addStretch()
        self.attribution.hide()
        self.connect_line.hide()

    # ---- the Game-db gate ----
    def set_gamedb(self, on: bool, local: bool = False):
        """Game-db on: all four sections. Only a Steam account (`local`, w-256):
        Deals and Upcoming from its wishlist, Free; no Backlog. Neither: only
        Free (a line says what the rest need); the section you had is kept and
        comes back when its data does."""
        has, backlog = bool(on) or bool(local), bool(on)
        if (has, backlog) == (self._gamedb, self._backlog):
            return
        if not has:
            self._remembered = self._section
        elif self._section == 'backlog' and not backlog:
            self._remembered = 'deals'
        self._gamedb, self._backlog = has, backlog
        for key in SIDE:
            self.seg.set_item_visible(key, backlog if key == 'backlog' else has)
        if has:
            self._section = self._remembered if self._remembered in dict(self.SECTIONS) \
                else 'deals'
            if self._section == 'backlog' and not backlog:
                self._section = 'deals'
        else:
            self._section = 'free'
        self._fill_tabs()
        self._fill()

    def has_deals(self) -> bool:
        """Deals and Upcoming have a source: Game-db, or the Steam wishlist."""
        return self._gamedb

    def load_catalogue(self):
        if self._gamedb:                       # FitGirl's search is a Game-db thing here
            super().load_catalogue()

    # ---- data ----
    def refresh_free(self, force: bool = False):
        fetched = self.free_res.get('fetched_at')
        old = not isinstance(fetched, (int, float)) or time.time() - fetched > freebies.MAX_AGE
        if self._free_busy or (self._free_loaded and not force and not old):
            return
        self._free_busy = True

        def done(data, err):
            self._free_busy = False
            try:
                if isinstance(data, dict) and isinstance(data.get('items'), list):
                    self.free_res = data
                else:                      # keep what is on screen, under the banner
                    self.free_res = {'items': [], 'fetched_at': None, **self.free_res,
                                     'stale': True,
                                     'error': {'message': err or "Giveaways are unavailable"}}
                self._free_loaded = True
                self._free_changed()
            except RuntimeError:           # the page is gone
                pass
        cli_json(['--freebies', '--json'] + (['--refresh'] if force else []), done, 60000)

    def free_items(self) -> list[dict]:
        """The giveaways still running on the ticked services."""
        return freebies.filter_services(freebies.current(self.free_res.get('items') or []),
                                        self._services)

    def _free_unseen(self) -> int:
        seen = set(self._free_seen)
        return sum(1 for g in self.free_items() if g['id'] not in seen)

    def emit_counts(self):
        """The Deals nav badge: games on sale plus free games not seen yet."""
        on_sale = int((self._data().get('radar') or {}).get('onSaleCount') or 0) \
            if self.res.get('summary') else 0
        self.counts.emit(on_sale + self._free_unseen())

    def _free_changed(self):
        self._fill_tabs()
        if self._section == 'free':
            self._fill()
        self.emit_counts()
        self.loaded.emit()

    def showEvent(self, ev):
        super().showEvent(ev)
        if self._section == 'free':
            self._mark_seen()

    def _mark_seen(self):
        """Looking at Free: its giveaways count as seen; ids that are gone
        are forgotten."""
        live = {g['id'] for g in freebies.current(self.free_res.get('items') or [])}
        shown = {g['id'] for g in self.free_items()}
        seen = sorted((set(self._free_seen) | shown) & live)
        if seen != self._free_seen:
            self._free_seen = seen
            self._save_state()
            self._fill_tabs()
            self.emit_counts()

    # ---- chips ----
    def _free_chips(self, lay):
        for key, *_rest in freebies.STORES:
            chip = self._chip(lay, freebies.CHIP[key], key in self._services,
                              lambda _=False, k=key: self._toggle_service(k))
            chip.setProperty('service', key)

    def _toggle_service(self, key: str):
        ticked = set(self._services) ^ {key}
        self._services = [s for s in freebies.SERVICES if s in ticked]
        self._save_state()
        self._fill_tabs()
        self._fill()
        self.emit_counts()
        for i in range(self.sub.count()):
            w = self.sub.itemAt(i).widget()
            if isinstance(w, QPushButton) and w.property('service') == key:
                w.setFocus()

    # ---- the section ----
    def _free_tags(self) -> tuple[str, str]:
        n = len(self.free_items())
        count = f"{n} free now" if self._free_loaded else ''
        ago = fmt_ago(self.free_res.get('fetched_at'))
        sync = f"updated {ago}" if ago else ("Loading…" if self._free_busy else '')
        return count, sync

    def _free_banner(self) -> str:
        err = self.free_res.get('error')
        if not isinstance(err, dict):
            return ''
        ago = fmt_ago(self.free_res.get('fetched_at'))
        return html.escape(str(err.get('message') or "Giveaways are unavailable")) + (
            f" — showing the list from {ago}" if ago and self.free_res.get('items') else '')

    def _fill_free(self):
        """The Free section: a heading and a grid per store (w-200), fresh
        tiles each time (a handful), then the attribution link and, without
        Game-db, the connect line."""
        items = self.free_items()
        for key in [k for k in self._hosts if k == 'free' or str(k).startswith('free:')]:
            self._hosts.pop(key)[0].deleteLater()
        if not self._free_loaded:
            self.summary.setText("Loading free games…")
        else:
            self.summary.setText(f"{len(items)} free game{'s' if len(items) != 1 else ''} to "
                                 f"claim on your services" if items else "")
        for store, games in freebies.by_store(items, self._services):
            h = label(f"{freebies.LABEL[store]} · {len(games)}", "StoreHeading")
            self.list.addWidget(h)
            grid = self._host(f'free:{store}')
            for g in games:
                card = DealCard(g, 'free', None, set(), width=self._tile_w())
                card.activated.connect(self._open)
                self._cards.append(card)
                grid._cards.append(card)
            self._grids.append(grid)
        self._place()
        if self._free_loaded and not items:
            self.list.addWidget(EmptyState(G['deals'], EMPTY))
        if self.isVisible():
            self._mark_seen()


def late_imports():
    """Sibling imports, run by deals.py once DealsPage exists."""
    global cli_json, DealCard, EmptyState, G, label
    from .deals import DealCard
    from .jobs import cli_json
    from .theme import G
    from .widgets import EmptyState, label
