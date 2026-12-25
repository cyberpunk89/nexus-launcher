"""w-238 Vespers: the event file (dates, priority, palette contrast, knobs),
the free-to-play countdown plaque (Wishlist, Install in Steam, Install,
Play), and the pieces: the cracked glass on covers (hover only) and on
Theatre's focus card (only while effects run), the drip under Play (Motion
Full only) and the dripping wordmark. Every date is injected. Offscreen."""

import unittest
from datetime import date
from unittest import mock

import tests.sandbox  # noqa: E402,F401  (HOME -> a temp dir; before any nexus import)

try:
    from test_gui_layout import nx
    from test_event_widget import Hub
    from test_gui_ribbon import _RibbonWindow
except ImportError:             # run as tests.<module>
    from tests.test_gui_layout import nx
    from tests.test_event_widget import Hub
    from tests.test_gui_ribbon import _RibbonWindow

from nexus import events  # noqa: E402

if nx is not None:
    from PyQt6.QtCore import QPointF, Qt
    from PyQt6.QtGui import QEnterEvent
    from PyQt6.QtWidgets import QApplication, QLabel, QWidget
    from nexus.gui import dashboard as D
    from nexus.gui import event_widget as EW
    from nexus.gui import theme
    from nexus.gui.theme import EVENT, LOOK

REL = date(2026, 12, 11)


def vespers() -> events.Event:
    return next(e for e in events.bundled() if e.key == 'vespers')


class File(unittest.TestCase):
    def test_parses(self):
        ev = vespers()
        self.assertEqual((ev.name, ev.game, ev.appid), ("Vespers", "Path of Exile 2", 2694490))
        self.assertEqual((ev.start, ev.end, ev.release),
                         (date(2026, 12, 8), date(2026, 12, 25), REL))
        self.assertEqual((ev.priority, ev.free, ev.font), (1, True, 'grenze-gotisch'))
        self.assertEqual([lk['key'] for lk in ev.looks], ['vespers'])
        self.assertEqual(ev.looks[0]['partner'], 'none')        # solid crimson buttons
        self.assertEqual(ev.offer.format(name=ev.name, end=events.end_text(ev), game=ev.game),
                         "Try the Vespers look until 25 December? Your current look comes back after.")
        self.assertIn("Special events", ev.restored)

    def test_the_title_is_plain_text_only(self):
        ev = vespers()
        for text in (ev.offer, ev.restored, ev.name):
            self.assertNotIn("Exile", text)                    # only in `game`
        self.assertEqual(ev.jp, {})

    def test_knobs_resolve(self):
        k = events.resolve_knobs(vespers(), {})
        self.assertEqual((k['background'], k['background_strength'], k['cover_screen']),
                         ('stone', 'subtle', 'crack'))
        self.assertEqual((k['home_widget'], k['widget_art'], k['theatre_bg'], k['logo'],
                          k['play_style']), ('countdown', 'crown', 'nave', 'drip', 'drip'))
        self.assertFalse(k['play_ticket'] or k['jp_accents'] or k['sounds'] or k['confetti'])
        for knob in ('play_ticket', 'jp_accents', 'sounds', 'confetti'):
            self.assertNotIn(knob, vespers().knobs)            # not listed: no rows for them

    @unittest.skipIf(nx is None, "PyQt6 not available")
    def test_palette_reads_well(self):
        pal = theme.THEMES['vespers'][1]
        self.assertGreaterEqual(theme.contrast(pal['text'], pal['base']), 7.0)
        self.assertGreaterEqual(theme.contrast(pal['muted'], pal['surface']), 4.5)
        nx.apply_appearance({**nx.PRESETS['vespers'][1]})
        self.addCleanup(nx.apply_appearance, nx.APPEARANCE_DEFAULT)
        self.assertEqual(theme.P['on_accent'], pal['base'])
        self.assertGreaterEqual(theme.contrast(theme.P['on_accent'], theme.P['accent']), 4.5)
        self.assertEqual(theme.GRAD['dusk'][0], theme.GRAD['dusk'][1])   # no gradient

    @unittest.skipIf(nx is None, "PyQt6 not available")
    def test_festive_wearer_gets_vespers_and_festive_comes_back(self):
        from nexus.gui import seasons
        cat = [e for e in events.bundled() if e.key in ('festive', 'vespers')]
        own = {**nx.APPEARANCE_DEFAULT, 'theme': 'moon'}
        fest = next(e for e in cat if e.key == 'festive')
        block = seasons.after_try(events.clean_events(None), own, fest, date(2026, 12, 2))
        worn = {**own, **seasons.season_look(fest)}
        self.assertIs(seasons.should_offer(block, worn, date(2026, 12, 9), cat), vespers())
        self.assertIsNone(seasons.should_offer(block, worn, date(2026, 12, 7), cat))
        self.assertEqual(seasons.current(date(2026, 12, 26), cat).key, 'festive')


class Free(unittest.TestCase):
    """The free-to-play CTA: no price, no Pre-order."""
    INSTALLED = {'slug': 'poe2', 'appid': 2694490, 'launcher': 'steam://rungameid/2694490',
                 'source': 'steam', 'installed': True}
    OWNED = {**INSTALLED, 'installed': False}

    def setUp(self):
        if nx is None:
            self.skipTest("PyQt6 not available")

    def test_four_states(self):
        before, after = date(2026, 12, 6), date(2026, 12, 12)
        with mock.patch.object(EW, 'is_installed', side_effect=lambda g: g.get('installed')):
            self.assertEqual(EW.free_state(REL, before, None), 'wishlist')
            self.assertEqual(EW.free_state(REL, REL, None), 'steam')
            self.assertEqual(EW.free_state(REL, after, None), 'steam')
            self.assertEqual(EW.free_state(REL, before, self.OWNED), 'install')
            self.assertEqual(EW.free_state(REL, after, self.INSTALLED), 'play')
            self.assertEqual(EW.free_state(None, after, None), 'steam')

    def test_cta_texts_and_urls(self):
        url = "https://store.steampowered.com/app/2694490"
        got = {st: EW.free_cta(st, 2694490, url) for st in ('wishlist', 'steam', 'install', 'play')}
        self.assertEqual(got['wishlist'], ("Wishlist on Steam", "Opens the store page", url))
        self.assertEqual(got['steam'], ("Install in Steam", "Opens Steam",
                                        "steam://install/2694490"))
        self.assertEqual(got['install'][0], "Install")
        self.assertIsNone(got['install'][2])
        self.assertEqual(got['play'][0], "Play")
        self.assertIsNone(got['play'][2])
        self.assertNotIn('$', ''.join(x or '' for c in got.values() for x in c))

    def test_the_steam_url_is_one_the_cli_opens(self):
        from nexus.cli.running import _OPEN_URL_RE
        self.assertTrue(_OPEN_URL_RE.match(EW.free_cta('steam', 2694490, '')[2]))

    def test_plaque_lines(self):
        self.assertEqual(EW.plaque_lines(REL, date(2026, 12, 6)),
                         ("Coming 11 December", "Free from 11 December", "5", "days"))
        self.assertEqual(EW.plaque_lines(REL, date(2026, 12, 10))[2:], ("1", "day"))
        self.assertEqual(EW.plaque_lines(REL, REL), ("Out now", "Free to play", "11", "Dec"))
        self.assertEqual(EW.plaque_lines(None, REL)[0], "Out now")


@unittest.skipIf(nx is None, "PyQt6 not available")
class Plaque(unittest.TestCase):
    """The plaque on Home: Vespers' own Hub (the bundled file, not the fixture)."""

    def setUp(self):
        for patch in (mock.patch.dict(EVENT, {'key': 'vespers'}),
                      mock.patch.dict(EVENT['knobs'], {'home_widget': 'countdown',
                                                       'widget_art': 'plaque',
                                                       'play_ticket': False,
                                                       'play_style': 'drip'})):
            patch.start()
            self.addCleanup(patch.stop)

    def hub(self, today=date(2026, 12, 6), games=()):
        hub = Hub(today, games=games, summary={})
        hub._events_cat = [vespers()]
        return hub

    def make(self, hub, size='wide'):
        w = D.DASH_WIDGETS['event']()
        self.addCleanup(w.deleteLater)
        w.size_, w.options = size, {}
        w.bind(hub)
        w.fill(hub)
        return w

    @staticmethod
    def texts(w):
        return [lab.text() for lab in w.findChildren(QLabel) if not lab.isHidden()]

    @staticmethod
    def cta(w):
        from nexus.gui.ticket import TicketButton
        return next(b for b in w.findChildren(TicketButton) if not b.isHidden())

    def test_the_knob_picks_the_plaque(self):
        w = D.DASH_WIDGETS['event']()
        self.addCleanup(w.deleteLater)
        self.assertEqual(w.layout_key(None), 'plaque')
        with mock.patch.dict(EVENT['knobs'], {'widget_art': 'sleeve'}):
            self.assertEqual(w.layout_key(None), 'sleeve')
        self.assertTrue(issubclass(EW.LAYOUTS['plaque'], EW.LAYOUTS['sleeve']))

    def test_before_the_day_wishlist_opens_the_store(self):
        hub = self.hub()
        w = self.make(hub)
        t = self.texts(w)
        for want in ("Coming 11 December", "Path of Exile 2", "Free from 11 December",
                     "Opens the store page"):
            self.assertIn(want, t)
        plaque = w.findChild(EW.StonePlaque)
        self.assertEqual((plaque.numeral, plaque.word), ("5", "days"))
        b = self.cta(w)
        self.assertEqual(b.text(), "Wishlist on Steam")
        b.click()
        self.assertEqual(hub.opened, ["https://store.steampowered.com/app/2694490"])

    def test_out_and_not_in_the_library_installs_in_steam(self):
        hub = self.hub(date(2026, 12, 12))
        w = self.make(hub)
        self.assertIn("Out now", self.texts(w))
        b = self.cta(w)
        self.assertEqual(b.text(), "Install in Steam")
        b.click()
        self.assertEqual(hub.opened, ["steam://install/2694490"])

    def test_in_the_library_install_then_play(self):
        g = {'slug': 'poe2', 'display_name': 'Path of Exile 2', 'appid': 2694490,
             'source': 'steam', 'launcher': 'steam://rungameid/2694490'}
        with mock.patch.object(EW, 'is_installed', return_value=False):
            hub = self.hub(date(2026, 12, 12), games=[g])
            w = self.make(hub)
            self.assertEqual(self.cta(w).text(), "Install")
            self.cta(w).click()
        self.assertEqual(hub.pages, ['poe2'])                  # the game page, Install there
        with mock.patch.object(EW, 'is_installed', return_value=True):
            hub = self.hub(date(2026, 12, 12), games=[g])
            w = self.make(hub)
            self.assertEqual(self.cta(w).text(), "Play")

    def test_no_price_ever(self):
        hub = self.hub()
        hub.dealspage._data = lambda: {'wishlist': [{'appid': 2694490, 'price': {
            'currentStr': '€9.99', 'best': {'priceStr': '€1.00'}}}]}
        hub.config = {'gamedb_enabled': True}
        w = self.make(hub)
        self.assertFalse(any('€' in t for t in self.texts(w)))
        self.assertEqual(self.cta(w).text(), "Wishlist on Steam")

    def test_small_builds_too(self):
        w = self.make(self.hub(), 'small')
        self.assertEqual(self.cta(w).text(), "Wishlist on Steam")
        self.assertIsNotNone(w.findChild(EW.StonePlaque))

    def test_the_gate_makes_a_plain_plaque(self):
        from nexus.gui import effects
        w = self.make(self.hub())
        plaque = w.findChild(EW.StonePlaque)
        plaque.resize(140, 140)

        def drawn():
            with mock.patch.object(effects, 'mask_tile', wraps=effects.mask_tile) as mt:
                plaque.grab()
            return sorted({c.args[0] for c in mt.call_args_list})
        with mock.patch.dict(LOOK, {'glow': 0.5, 'contrast': False}):
            self.assertEqual(drawn(), ['drip-edge', 'stone'])
        for look in ({'glow': 0.0}, {'contrast': True}):
            with mock.patch.dict(LOOK, {'glow': 0.5, 'contrast': False, **look}):
                self.assertEqual(drawn(), [], look)

    def test_the_game_title_is_never_in_the_event_face(self):
        from PyQt6.QtGui import QFont
        from nexus.gui.event_widget import RecordSleeve
        made = []

        class Rec(QFont):
            def __init__(self, *a):
                made.append(a)
                super().__init__(*a)
        with mock.patch.object(theme.FONTS, 'display', 'Grenze Gotisch'), \
                mock.patch.object(EW, 'QFont', Rec):
            for art in ('plaque', 'sleeve'):
                with mock.patch.dict(EVENT['knobs'], {'widget_art': art}):
                    w = self.make(self.hub())
                    title = next(lab for lab in w.findChildren(QLabel)
                                 if lab.text() == "Path of Exile 2")
                    self.assertNotEqual(title.font().family(), 'Grenze Gotisch', art)
            rs = RecordSleeve()
            self.addCleanup(rs.deleteLater)
            rs.resize(150, 96)
            rs.set_state(0.2, "Path of Exile 2")
            made.clear()
            rs.grab()
        self.assertTrue(made)
        self.assertNotIn(('Grenze Gotisch',), made)            # the sleeve's title: the UI face

    def test_crown_has_the_same_lines_and_button(self):
        with mock.patch.dict(EVENT['knobs'], {'widget_art': 'crown'}):
            w = D.DASH_WIDGETS['event']()
            self.addCleanup(w.deleteLater)
            self.assertEqual(w.layout_key(None), 'crown')
            hub = self.hub()
            w = self.make(hub)
            self.assertIsNone(w.findChild(EW.StonePlaque))
            crown = w.findChild(EW.ThornCrown)
            self.assertEqual((crown.numeral, crown.word), ("5", "days"))
            for want in ("Coming 11 December", "Path of Exile 2", "Free from 11 December"):
                self.assertIn(want, self.texts(w))
            self.assertEqual(self.cta(w).text(), "Wishlist on Steam")
            out = self.make(self.hub(date(2026, 12, 12)))
            self.assertEqual(self.cta(out).text(), "Install in Steam")
            self.assertEqual(out.findChild(EW.ThornCrown).numeral, "11")

    def test_crown_follows_the_gate(self):
        from nexus.gui import effects
        crown = EW.ThornCrown()
        self.addCleanup(crown.deleteLater)
        crown.resize(136, 146)
        crown.set_text("5", "days")

        def drawn():
            with mock.patch.object(effects, 'mask_tile', wraps=effects.mask_tile) as mt:
                crown.grab()
            return sorted({c.args[0] for c in mt.call_args_list})
        with mock.patch.dict(EVENT['knobs'], {'widget_art': 'crown'}):
            with mock.patch.dict(LOOK, {'glow': 0.5, 'contrast': False}):
                self.assertEqual(drawn(), ['crown', 'drop'])
            for look in ({'glow': 0.0}, {'contrast': True}):
                with mock.patch.dict(LOOK, {'glow': 0.5, 'contrast': False, **look}):
                    self.assertEqual(drawn(), [], look)

    def test_the_numeral_is_in_the_event_face(self):
        with mock.patch.object(theme.FONTS, 'display', 'Grenze Gotisch'):
            w = self.make(self.hub())
            self.assertEqual(w.findChild(EW.StonePlaque).numeral_font().family(), 'Grenze Gotisch')


@unittest.skipIf(nx is None, "PyQt6 not available")
class Pieces(unittest.TestCase):
    """The cracked glass, the drip under Play and the dripping wordmark: each
    only while Vespers is worn, the gate open, and (where it moves) Motion
    lets it."""

    def setUp(self):
        for patch in (mock.patch.dict(EVENT, {'key': 'vespers'}),
                      mock.patch.dict(EVENT['knobs'], {'cover_screen': 'crack', 'play_style': 'drip',
                                                       'play_ticket': False, 'logo': 'drip'}),
                      mock.patch.dict(LOOK, {'glow': 0.5, 'contrast': False})):
            patch.start()
            self.addCleanup(patch.stop)

    def tile(self, theatre=False):
        from nexus.gui.tiles import GameTile
        g = {'slug': 'g0', 'display_name': 'Kestrel Run', 'source': 'nexus', 'launcher': '/g0',
             'installed': True}
        t = GameTile(g, width=150, theatre=theatre)
        self.addCleanup(t.deleteLater)
        return t

    def cracks(self, t):
        from nexus.gui import effects
        with mock.patch.object(effects, 'mask_tile', wraps=effects.mask_tile) as mt:
            t.grab()
        return [c.args[0] for c in mt.call_args_list if c.args[0].startswith('crack')]

    def test_cover_crack_only_on_hover(self):
        t = self.tile()
        t._hover = 0.0
        self.assertEqual(self.cracks(t), [])
        t._hover = 1.0
        self.assertEqual(self.cracks(t), ['crack-light'])
        with mock.patch.dict(EVENT['knobs'], {'cover_screen': 'subtle'}):
            self.assertEqual(self.cracks(t), [])
        with mock.patch.dict(LOOK, {'contrast': True}):
            self.assertEqual(self.cracks(t), [])               # the gate: High contrast

    def test_theatre_crack_only_while_effects_run(self):
        from nexus.gui import tiles
        t = self.tile(theatre=True)
        t.show()
        self.addCleanup(t.hide)
        with mock.patch.object(tiles, 'anim_ms', return_value=0):     # reduced / off
            t._crack_focus()
        self.assertIsNone(t._crack_anim)
        self.assertEqual(self.cracks(t), [])                 # nothing drawn either
        with mock.patch.object(tiles, 'anim_ms', side_effect=lambda ms, kind='move': ms):
            t._crack_focus()
        self.assertIsNotNone(t._crack_anim)
        self.assertEqual(t._crack_anim.animationAt(0).duration(), theme.MS['crack'])
        t._crack_anim.stop()
        t.crackT = 0.6
        self.assertEqual(self.cracks(t), ['crack-dense'])
        t.hide()
        self.assertEqual(t.crackT, 0.0)                       # hidden: healed at once

    def test_stage_pieces_are_stepped_corner_tiles(self):
        from nexus.gui import effects
        art = D.StageArt()
        self.addCleanup(art.deleteLater)
        sizes = []
        for w in (1180, 1190, 1200):
            art.resize(w, 420)
            with mock.patch.object(effects, 'mask_tile', wraps=effects.mask_tile) as mt:
                art.grab()
            got = {c.args[0]: c.args[1:3] for c in mt.call_args_list}
            crack, edge = got['crack-light'], got['drip-edge']
            self.assertEqual(crack[0], crack[1])                    # a square corner tile
            self.assertLess(crack[0], w * 0.4)                       # about a third of the width
            self.assertEqual(crack[0] % art.PIECE_STEP, 0)
            self.assertEqual(edge[1], theme.scaled(art.DRIP_EDGE_H))
            sizes.append((crack, edge))
        self.assertEqual(len(set(sizes)), 1)                          # a few px: the same tiles
        with mock.patch.dict(EVENT['knobs'], {'play_style': 'plain'}), \
                mock.patch.object(effects, 'mask_tile', wraps=effects.mask_tile) as mt:
            art.grab()
        self.assertNotIn('drip-edge', [c.args[0] for c in mt.call_args_list])

    def play(self):
        from nexus.gui.ticket import TicketButton
        host = QWidget()
        self.addCleanup(host.deleteLater)
        b = TicketButton("Play", parent=host)
        b.resize(200, 44)
        host.resize(300, 120)
        host.show()
        return b

    def test_play_drip_only_at_motion_full(self):
        from nexus.gui import ticket
        b = self.play()
        enter = QEnterEvent(QPointF(5, 5), QPointF(5, 5), QPointF(5, 5))
        for lvl in ('reduced', 'off'):
            with mock.patch.object(ticket, 'level', return_value=lvl):
                self.assertFalse(b.dripping(), lvl)
                QApplication.sendEvent(b, enter)
                self.assertIsNone(b._tail, lvl)
        with mock.patch.object(ticket, 'level', return_value='full'):
            self.assertTrue(b.dripping())
            with mock.patch.dict(EVENT['knobs'], {'play_ticket': True}):
                self.assertFalse(b.dripping())                # the ticket wins, no drip
            QApplication.sendEvent(b, enter)
        self.assertIsInstance(b._tail, ticket.DripTail)
        self.assertIs(b._tail.parentWidget(), b.window())      # over the window: never clipped
        self.assertTrue(b._tail.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents))

    def test_wordmark_drip_follows_the_gate(self):
        from nexus.gui.topbar import Wordmark
        wm = Wordmark()
        self.addCleanup(wm.deleteLater)
        for look in ({'glow': 0.0}, {'contrast': True}):
            with mock.patch.dict(LOOK, look):
                wm.sync()
                self.assertEqual(wm.logo, 'default', look)
        wm.sync()
        self.assertEqual(wm.logo, 'drip')

    def test_drip_tail_swaps_and_follows_the_button(self):
        from nexus.gui import ticket
        b = self.play()
        enter = QEnterEvent(QPointF(5, 5), QPointF(5, 5), QPointF(5, 5))
        with mock.patch.object(ticket, 'level', return_value='full'):
            QApplication.sendEvent(b, enter)
            old = b._tail
            b.move(30, 20)
            self.assertEqual(old.x() + old.width() // 2,
                             b.x() + b.width() - round(b.height() * ticket.DripTail.INSET))
            self.assertEqual(old.y(), b.y() + b.height() - 1)       # host is the window here
            other = QWidget()
            self.addCleanup(other.deleteLater)
            other.resize(300, 120)
            b.setParent(other)
            b.show()
            with mock.patch.object(old, 'deleteLater') as gone:
                QApplication.sendEvent(b, enter)
            gone.assert_called_once()
        self.assertIsNot(b._tail, old)
        self.assertIs(b._tail.parentWidget(), other)            # the new window

    def test_the_drip_gathers_a_bead_then_lets_go(self):
        from nexus.gui import ticket
        b = self.play()
        b.resize(200, 50)
        with mock.patch.object(ticket, 'level', return_value='full'):
            QApplication.sendEvent(b, QEnterEvent(QPointF(5, 5), QPointF(5, 5), QPointF(5, 5)))
        tail = b._tail
        tail.place()
        from PyQt6.QtCore import QRectF
        from PyQt6.QtGui import QPainterPath

        def tip(path):                                             # its lower half
            r = path.boundingRect()
            cut = QPainterPath()
            cut.addRect(QRectF(r.left() - 1, r.center().y(), r.width() + 2, r.height()))
            return path.intersected(cut).boundingRect()
        stalk = tail.shape(0.4).boundingRect()
        full = tail.shape(1.0).boundingRect()
        self.assertLess(tip(tail.shape(0.4)).width(), 50 * 0.09)   # a stalk first, no bead yet
        self.assertAlmostEqual(tip(tail.shape(1.0)).width(), 50 * tail.BEAD, delta=2)   # a bead
        self.assertAlmostEqual(full.height(), 50 * tail.LENGTH, delta=50 * 0.08)
        self.assertGreater(full.height(), stalk.height())
        fallen = tail.shape(1.0, 0.5).boundingRect()
        self.assertGreater(fallen.top(), full.top() + 5)          # let go: the bead alone, lower
        b._drip_t = 1.0
        from nexus.gui import motion
        with mock.patch.object(motion, 'level', return_value='off'):
            b.let_go()                                             # no motion: gone at once
        self.assertEqual((b._drip_t, b._fall_t), (0.0, 0.0))

    def test_wordmark_drips_in_the_event_face_and_is_taller(self):
        from nexus.gui.topbar import Wordmark
        wm = Wordmark()
        self.addCleanup(wm.deleteLater)
        with mock.patch.dict(EVENT['knobs'], {'logo': 'drip'}), \
                mock.patch.object(theme.FONTS, 'display', 'Grenze Gotisch'):
            wm.sync()
            self.assertEqual(wm.logo, 'drip')
            self.assertEqual(wm._event_font().family(), 'Grenze Gotisch')
            self.assertEqual(wm._event_text(), "Nexus")       # mixed case, not capitals
            tall = wm.height()
            with mock.patch.dict(EVENT['knobs'], {'logo': 'seal'}):
                wm.sync()
                fm_h = wm._lettering_size()[1]
            wm.sync()
            self.assertGreater(tall, fm_h)                     # the drip room under the letters
        with mock.patch.dict(EVENT, {'key': None}):
            wm.sync()
            self.assertEqual(wm.logo, 'default')


@unittest.skipIf(nx is None, "PyQt6 not available")
class HomeCard(_RibbonWindow):
    """Every event with a Home widget: worn the first time, its card goes to
    the top of Home, once per event; a card the user removes stays removed;
    it leaves Home when the event ends."""

    def setUp(self):
        super().setUp()
        self.addCleanup(lambda: theme.EVENT.update(key=None, knobs={}))
        self.own = dict(self.win.prefs.appearance)
        self.win.prefs.events = events.clean_events(None)

    def wear(self, key):
        self.win.set_appearance({**self.win.prefs.appearance, **nx.PRESETS[key][1]}, save=False)
        QApplication.processEvents()

    def unwear(self):
        self.win.set_appearance(dict(self.own), save=False)
        QApplication.processEvents()

    def item(self):
        return next(i for i in self.win.prefs.dashboard if i['id'] == 'event')

    def test_worn_puts_the_card_at_the_top_once(self):
        w = self.win
        self.assertTrue(self.item()['hidden'])                      # Add widgets only, as before
        self.wear('vespers')
        ids = [i['id'] for i in w.prefs.dashboard if not i['hidden']]
        self.assertEqual(ids[:2], ['stage', 'event'])               # under the Stage, first card
        self.assertEqual(self.item()['size'], 'wide')
        self.assertEqual(w.prefs.events['placed'], ['vespers'])
        self.assertNotIn('event', w.dashboard._skip())

    def test_a_removed_card_is_not_added_again(self):
        w = self.win
        self.wear('vespers')
        self.item()['hidden'] = True                                # the user removes it
        self.unwear()
        self.wear('vespers')
        self.assertTrue(self.item()['hidden'])
        # a restart: the saved blocks read back
        import json
        ev_block = events.clean_events(json.loads(json.dumps(w.prefs.events)))
        dash = D.dash_normalize(json.loads(json.dumps(w.prefs.dashboard)))
        self.assertEqual(ev_block['placed'], ['vespers'])
        self.assertEqual(dash, w.prefs.dashboard)                   # the layout round-trips
        w.prefs.events, w.prefs.dashboard = ev_block, dash
        self.unwear()
        self.wear('vespers')
        self.assertTrue(self.item()['hidden'])

    def test_each_event_once_and_gone_when_it_ends(self):
        from nexus.gui import home_feed
        w = self.win
        # the doors are open until Christmas Eve only, whatever today is
        w.dashboard.feed.data = None
        day = mock.patch.object(home_feed, 'today', return_value=date(2026, 12, 9))
        day.start()
        self.addCleanup(day.stop)
        self.wear('festive')                                        # advent doors
        self.assertEqual(w.prefs.events['placed'], ['festive'])
        self.assertFalse(self.item()['hidden'])
        self.assertNotIn('event', w.dashboard._skip())
        self.unwear()
        self.assertIn('event', w.dashboard._skip())                # no event: off Home
        self.assertFalse(self.item()['hidden'])                    # back when one is worn
        self.wear('vespers')
        self.assertEqual(w.prefs.events['placed'], ['festive', 'vespers'])

    def test_no_home_widget_no_card(self):
        w = self.win
        with mock.patch.dict(events.KNOBS):
            w.prefs.events = {**w.prefs.events, 'by_key': {'vespers': {
                'offered': None, 'tried': False, 'knobs': {'home_widget': 'none'}}}}
            self.wear('vespers')
        self.assertNotIn('placed', w.prefs.events)
        self.assertTrue(self.item()['hidden'])

    def test_place_first_keeps_the_rest_in_order(self):
        items = D.dash_normalize(None)
        out = D.dash_place_first(items, 'event', 'wide')
        rest = [i['id'] for i in out if i['id'] != 'event']
        self.assertEqual(rest, [i['id'] for i in items if i['id'] != 'event'])
        no_stage = [dict(i, hidden=True) if i['id'] == 'stage' else i for i in items]
        self.assertEqual(D.dash_place_first(no_stage, 'event')[0]['id'], 'event')


if __name__ == '__main__':
    unittest.main()
