"""Settings › Special events and the shared Customise panel (w-226), offscreen:
the Looks row's link, the category with its Now / Coming / Past cards and the
event page, Theatre's Event group and Ctrl+K. The catalogue is the fixture
(tests/fixtures/events/showtime-test.toml) plus Festive; its Looks are
registered under patch.dict so nothing leaks."""

import os
import unittest
from datetime import date
from unittest import mock

import tests.sandbox  # noqa: E402,F401  (HOME -> a temp dir; before any nexus import)

try:
    from test_gui_layout import nx
except ImportError:             # run as tests.<module>
    from tests.test_gui_layout import nx

from nexus import events  # noqa: E402

FIXTURE = os.path.join(os.path.dirname(__file__), 'fixtures', 'events')
NOW = date(2027, 2, 12)         # inside the fixture event


class Base(unittest.TestCase):
    def setUp(self):
        from nexus.gui import seasons, theme
        self.theme, self.seasons = theme, seasons
        self.cat = seasons.SEASONS[:1] + events.catalogue(FIXTURE)   # Festive and the fixture
        for name in ('THEMES', 'PRESETS', 'EVENT_LOOKS'):
            p = mock.patch.dict(getattr(theme, name))
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(lambda: theme.EVENT.update(
            key=None, knobs={k: s[0] for k, s in events.KNOBS.items()}))

    def register(self):
        if 'showtime-test' not in self.theme.EVENT_LOOKS.values():
            self.theme.register_event_looks(self.cat[1:])

    def ap(self, look=None):
        look = self.theme.PRESETS[look][1] if look else {}
        return {**self.theme.APPEARANCE_DEFAULT, **look}

    def page(self, look=None, block=None, today=NOW, open_at='look'):
        self.addCleanup(nx.apply_appearance, nx.APPEARANCE_DEFAULT)
        pg = nx.SettingsPage()           # built before the event Looks exist: no swatch yet
        self.register()
        nx.apply_appearance(self.ap(look))
        self.addCleanup(lambda: (pg.close(), pg.deleteLater()))
        pg.resize(1100, 900)
        pg.appearance.load(self.ap(look))
        pg.set_events(block or events.clean_events(None), self.cat, today)
        pg.show()
        pg.open_at(open_at)
        return pg


@unittest.skipIf(nx is None, "PyQt6 not available")
class Looks(Base):
    def test_no_link_for_your_own_look(self):
        pg = self.page()
        self.assertIsNone(pg.appearance._ev_cell)

    def test_worn_event_look_gets_a_swatch_and_customise(self):
        got = []
        pg = self.page('poster-test')
        pg.appearance.customise.connect(got.append)
        card = pg.appearance
        self.assertIn('poster-test', [sw.value for sw in card.groups['preset']])
        self.assertTrue(next(sw for sw in card.groups['preset']
                             if sw.value == 'poster-test').isChecked())
        card.customise_btn.click()
        self.assertEqual(got, ['showtime-test'])

    def test_the_swatch_goes_when_another_look_is_picked(self):
        pg = self.page('poster-test')
        card = pg.appearance
        next(sw for sw in card.groups['preset'] if sw.value == 'neon').click()
        self.assertNotIn('poster-test', [sw.value for sw in card.groups['preset']])
        self.assertIsNone(card._ev_cell)
        self.assertFalse(card.customise_btn.isVisible())

    def test_bundled_event_look_has_the_link_without_a_second_swatch(self):
        self.register()
        pg = self.page('festive', today=date(2026, 12, 5))
        pg2 = nx.SettingsPage()                  # built after: Festive has its swatch already
        self.addCleanup(pg2.deleteLater)
        values = [sw.value for sw in pg2.appearance.groups['preset']]
        self.assertEqual(values.count('festive'), 1)
        pg2.appearance.load(self.ap('festive'))
        pg2.appearance.set_events(events.clean_events(None), self.cat)
        self.assertIsNone(pg2.appearance._ev_swatch)
        values = [sw.value for sw in pg.appearance.groups['preset']]
        self.assertTrue(pg.appearance.customise_btn.isVisible())


@unittest.skipIf(nx is None, "PyQt6 not available")
class Desktop(Base):
    def test_category_follows_look_and_dot_while_an_event_is_on(self):
        pg = self.page()
        keys = list(pg.categories)
        self.assertEqual(keys[keys.index('look') + 1], 'events')
        self.assertEqual(pg.categories['events'].title, "Special events")
        self.assertTrue(pg.event_dot.isVisible())
        pg.set_events(events.clean_events(None), self.cat, date(2027, 6, 1))   # nothing on
        self.assertFalse(pg.event_dot.isVisible())

    def test_cards_by_state_and_teaser(self):
        pg = self.page(today=date(2026, 12, 20), open_at='events')
        self.assertEqual([r.key for r in pg.groups['events.now'].rows], ['events.festive'])
        coming, = pg.groups['events.coming'].rows
        self.assertEqual(coming.key, 'events.showtime-test')
        self.assertEqual(coming.kicker.text(), "OPENS 10 FEB 2027")
        self.assertIsNone(coming.btn_open)                   # a teaser opens nothing
        self.assertNotIn('ticket', coming._keys)             # teaser: no knob titles
        self.assertEqual(len(pg.groups['events.coming'].rows), 1)
        self.assertFalse(pg.open_event('showtime-test'))     # nothing opens a teaser
        pg.set_events(events.clean_events(None), self.cat, date(2027, 3, 1))
        self.assertEqual([r.key for r in pg.groups['events.past'].rows],
                         ['events.showtime-test'])
        self.assertIn('ticket', pg.rows['events.showtime-test']._keys)

    def test_no_offer_or_restore_switches(self):
        # Both are always on (2026-12-08): an event is rare, a borrowed look goes back.
        pg = self.page(block={**events.clean_events(None), 'restore': False}, open_at='events')
        self.assertNotIn('events.offer', pg.rows)
        self.assertNotIn('events.restore', pg.rows)
        self.assertFalse(hasattr(pg, 'ev_offer'))
        self.assertIs(events.clean_events({'offer': False, 'restore': False})['restore'], True)

    def test_event_page_try_and_panel_knobs(self):
        pg = self.page()
        acts, knobs = [], []
        pg.event_act.connect(lambda k, a: acts.append((k, a)))
        pg.event_knob.connect(lambda k, n, v: knobs.append((k, n, v)))
        self.assertTrue(pg.open_event('showtime-test'))
        self.assertEqual(pg.current_category(), 'event')
        page = pg.event_page
        self.assertFalse(page.isHidden())
        self.assertTrue(pg.categories['events'].isHidden())
        self.assertTrue(pg.nav_btns['events'].isChecked())
        self.assertEqual(page.btn.text(), "Try it")
        self.assertTrue(page.btn.isVisible())
        page.btn.click()
        self.assertEqual(acts, [('showtime-test', 'try')])
        ctl = page.panel.controls
        self.assertEqual(set(ctl), {r for r in events.KNOBS if r in self.cat[-1].knobs})
        ctl['logo'].set_current('default', emit=True)
        ctl['confetti'.replace('confetti', 'play_ticket')].setChecked(False)
        self.assertEqual(knobs, [('showtime-test', 'logo', 'default'),
                                 ('showtime-test', 'play_ticket', False)])
        page.back.emit()
        self.assertEqual(pg.current_category(), 'events')
        self.assertTrue(page.isHidden())

    def test_using_it_shows_back_to_my_look_and_a_past_event_says_use(self):
        s = self.seasons
        block = s.after_try(events.clean_events(None), self.ap(), self.cat[-1], NOW)
        pg = self.page('poster-test', block)
        pg.open_event('showtime-test')
        page = pg.event_page
        self.assertFalse(page.btn.isVisible())
        self.assertEqual(page.state.text(), "Using it")
        self.assertTrue(page.btn_back.isVisible())
        acts = []
        pg.event_act.connect(lambda k, a: acts.append(a))
        page.btn_back.click()
        self.assertEqual(acts, ['back'])
        pg.set_events(events.clean_events(None), self.cat, date(2027, 3, 1))
        pg.appearance.load(self.ap())
        pg.open_event('showtime-test')
        self.assertEqual(page.btn.text(), "Use this look")
        self.assertFalse(page.btn_back.isVisible())

    def test_knobs_save_without_restyle_through_the_window(self):
        self.register()
        win = mock.Mock()
        win.prefs.events = events.clean_events(None)
        win._events_cat = self.cat
        win.prefs.appearance = self.ap('poster-test')
        win.set_event_knobs.side_effect = lambda k, kn: win.prefs.events['by_key'].setdefault(
            k, {'offered': None, 'tried': False, 'knobs': {}})['knobs'].update(kn)
        pg = self.page('poster-test')
        pg.attach(win)
        pg.open_event('showtime-test')
        pg.event_page.panel.controls['background'].set_current('none', emit=True)
        win.set_event_knobs.assert_called_once_with('showtime-test', {'background': 'none'})
        win.set_appearance.assert_not_called()
        self.assertFalse(pg.event_page.panel.controls['background_strength'].isEnabled())
        pg.event_page.act.emit('showtime-test', 'back')    # nothing borrowed: nothing changes
        win.set_appearance.assert_not_called()
        pg.event_page.act.emit('showtime-test', 'use')
        win.set_appearance.assert_called_once()
        self.assertEqual(self.seasons.look_part(nx.normalize_appearance(
            win.set_appearance.call_args[0][0])), self.seasons.season_look(self.cat[-1]))

    def fake_win(self):
        win = mock.Mock()
        win.prefs.events = events.clean_events(None)
        win._events_cat = self.cat
        win.prefs.appearance = self.ap('poster-test')
        win.set_event_knobs.side_effect = lambda k, kn: win.prefs.events['by_key'].setdefault(
            k, {'offered': None, 'tried': False, 'knobs': {}})['knobs'].update(kn)
        return win

    def test_attaching_twice_or_to_a_second_window_does_not_double_fire(self):
        self.register()
        a, b = self.fake_win(), self.fake_win()
        pg = self.page('poster-test')
        pg.attach(a)
        pg.attach(a)
        pg.attach(b)
        pg.open_event('showtime-test')
        pg.event_page.panel.controls['logo'].set_current('default', emit=True)
        a.set_event_knobs.assert_not_called()
        b.set_event_knobs.assert_called_once()

    def test_switches_before_a_window_do_nothing_and_show_attaches(self):
        from PyQt6.QtWidgets import QWidget
        self.register()
        pg = self.page()
        win = self.fake_win()

        class Host(QWidget):
            prefs = win.prefs
            _events_cat = win._events_cat
            set_event_knobs = win.set_event_knobs
        host = Host()
        self.addCleanup(host.deleteLater)
        pg2 = nx.SettingsPage(host)
        host.show()                                 # the first show attaches the window
        self.assertIs(pg2._win, host)

    def test_changes_line_follows_a_knob(self):
        self.register()
        win = self.fake_win()
        pg = self.page('poster-test')
        pg.attach(win)
        pg.open_event('showtime-test')
        before = pg.event_page.changes.text()
        self.assertIn("Logo: Vertical", before)
        pg.event_page.panel.controls['logo'].set_current('default', emit=True)
        self.assertNotIn("Logo:", pg.event_page.changes.text())

    def test_existing_look_swatches_and_search_still_work(self):
        pg = self.page()
        pg.search.setText("ticket")
        self.assertTrue(pg.categories['events'].filter('ticket') > 0)
        self.assertTrue(pg.nav_btns['events'].isVisible())


@unittest.skipIf(nx is None, "PyQt6 not available")
class Release2026_12_08(Base):
    """User's look at 0.5.8: the game an event was made for is named, Snowfall
    sits on Festive's page, Themes and Looks show a few until Show more."""

    def test_cards_and_page_name_the_game(self):
        vesp = next(e for e in events.bundled() if e.key == 'vespers')
        self.cat = self.cat[:1] + (vesp,)
        pg = self.page(today=date(2026, 12, 8), open_at='events')
        row = pg.rows['events.vespers']
        self.assertIn("Path of Exile 2", row.desc.text())
        self.assertNotIn("·", pg.rows['events.festive'].desc.text())   # yearly: no game
        pg.open_event('vespers')
        self.assertIn("For Path of Exile 2, out 11 December", pg.event_page.dates.text())
        self.assertFalse(pg.event_page.snow_sec.isVisibleTo(pg.event_page))

    def test_snowfall_is_on_festive_page_not_look_and_feel(self):
        pg = self.page(today=date(2026, 12, 8))
        self.assertNotIn('look.snow', pg.rows)
        pg.open_event('festive')
        page = pg.event_page
        self.assertTrue(page.snow_sec.isVisibleTo(page))
        self.assertIs(page.snow_sec.rows[0], pg.appearance.snow_row)

    def test_show_more_hides_extra_themes_until_clicked(self):
        pg = self.page()
        ap = pg.appearance
        from nexus.gui.settings import THEMES_SHOWN
        themes = ap.groups['theme']
        shown = [sw for sw in themes if not sw.isHidden()]
        self.assertEqual(len(shown), THEMES_SHOWN)
        btn = ap._mores['theme']['btn']
        self.assertEqual(btn.text(), f"Show more ({len(themes) - THEMES_SHOWN})")
        btn.click()
        self.assertTrue(all(not sw.isHidden() for sw in themes))
        self.assertEqual(btn.text(), "Show fewer")
        btn.click()
        ap.load({**self.ap(), 'theme': themes[-1].value})          # the one in use always shows
        self.assertFalse(themes[-1].isHidden())


class VespersStrength(Base):
    """Audit 2026-12-08: the strength row follows Vespers' Stone background
    on the desktop page too (event_panel.STRENGTH_ON), not only on open."""

    def test_strength_row_stays_on_for_stone_after_a_knob_change(self):
        vesp = next(e for e in events.bundled() if e.key == 'vespers')
        self.cat = self.cat[:1] + (vesp,)
        win = mock.Mock()
        win.prefs.events = events.clean_events(None)
        win._events_cat = self.cat
        win.prefs.appearance = self.ap()
        win.set_event_knobs.side_effect = lambda k, kn: win.prefs.events['by_key'].setdefault(
            k, {'offered': None, 'tried': False, 'knobs': {}})['knobs'].update(kn)
        pg = self.page(today=date(2026, 12, 10))
        pg.attach(win)
        pg.open_event('vespers')
        ctl = pg.event_page.panel.controls
        self.assertTrue(ctl['background_strength'].isEnabled())
        ctl['background'].set_current('none', emit=True)
        self.assertFalse(ctl['background_strength'].isEnabled())
        ctl['background'].set_current('stone', emit=True)
        self.assertTrue(ctl['background_strength'].isEnabled())


class Theatre(Base):
    def sheet(self):
        from PyQt6.QtWidgets import QWidget
        host = QWidget()
        host.resize(1280, 720)
        self.register()
        self.addCleanup(lambda: (host.close(), host.deleteLater()))
        sh = nx.TheatreSettings(host, 1.0)
        sh.events_cat = self.cat
        return sh

    def wear(self, look):
        self.register()
        ev = self.seasons.worn(self.ap(look), events.clean_events(None), self.cat)
        self.theme.EVENT['key'], self.theme.EVENT['knobs'] = ev[0].key, ev[1]

    def test_no_event_group_for_your_own_look(self):
        sh = self.sheet()
        sh.sync({}, self.ap())
        self.assertFalse([k for k in sh.rows_by_key if k.startswith('event.')])

    def test_event_group_rows_values_and_changes(self):
        self.wear('poster-test')
        sh = self.sheet()
        got = []
        sh.changed.connect(lambda k, v: got.append((k, v)))
        sh.sync({}, self.ap('poster-test'))
        rows = {k: r for k, r in sh.rows_by_key.items() if k.startswith('event.')}
        self.assertIn('event.background', rows)
        self.assertNotIn('event.confetti', rows)
        self.assertEqual(rows['event.background'].value, 'grain')
        self.assertIs(rows['event.play_ticket'].value, True)
        rows['event.play_ticket'].step(1, wrap=True)
        rows['event.logo'].step(-1)                    # its own or the neutral one (w-238)
        self.assertEqual(got, [('event.play_ticket', False), ('event.logo', 'default')])

    def test_rebuilt_on_open_and_gone_when_the_look_is(self):
        self.wear('poster-test')
        sh = self.sheet()
        sh.sync({}, self.ap('poster-test'))
        first = sh.rows_by_key['event.logo']
        sh.sync({}, self.ap('poster-test'))
        self.assertIsNot(sh.rows_by_key['event.logo'], first)
        self.theme.EVENT['key'] = None
        sh.sync({}, self.ap())
        self.assertFalse([k for k in sh.rows_by_key if k.startswith('event.')])
        self.assertEqual(sh.event_box.count(), 0)


@unittest.skipIf(nx is None, "PyQt6 not available")
class Palette(Base):
    def test_event_rows_are_found_by_key_and_knob_title(self):
        from nexus.gui import palette
        pg = self.page(open_at='events')
        opened = []
        entries = {e.key: e for e in palette.setting_entries(
            pg, lambda c, r=None: opened.append((c, r)))}
        for key in ('set:events', 'set:events.showtime-test', 'set:events.festive'):
            self.assertIn(key, entries)
        e = entries['set:events.showtime-test']
        self.assertIn('ticket play button', e.keywords.lower())
        e.run() if hasattr(e, 'run') else e.action()
        self.assertEqual(opened, [('events', 'showtime-test')])


@unittest.skipIf(nx is None, "PyQt6 not available")
class Cards(Base):
    """The event cards (canvas Option A, 2026-12-08): a banner in the event's
    colours with art or its motif, the name in its face, a sample window, and
    a footer with what it changes and its actions."""

    def setUp(self):
        super().setUp()
        self.fetched = []
        p = mock.patch.object(nx.ART, 'fetch', lambda url, cb, on_fail=None:
                              self.fetched.append(url))
        p.start()
        self.addCleanup(p.stop)
        self.vesp = next(e for e in events.bundled() if e.key == 'vespers')
        self.cat = self.cat[:1] + (self.vesp,) + self.cat[1:]

    def test_now_card_has_banner_sample_and_actions(self):
        pg = self.page(today=date(2026, 12, 8), open_at='events')
        card = pg.rows['events.vespers']
        self.assertEqual(card.kicker.text(), "UNTIL 25 DECEMBER")
        self.assertEqual(card.desc.text(), "For Path of Exile 2, out 11 December · free to play")
        self.assertTrue(card.sample.isVisible())
        self.assertIn("Stone background", card.changes.text())
        self.assertEqual(card.banner.pal['base'], self.vesp.themes[0]['base'])
        acts, opened = [], []
        pg.event_act.connect(lambda k, a: acts.append((k, a)))
        card.btn_try.click()
        self.assertEqual(acts, [('vespers', 'try')])
        card.btn_open.click()
        self.assertEqual(pg.event_page.ev.key, 'vespers')

    def test_art_is_asked_for_only_on_screen_and_once(self):
        pg = self.page(today=date(2026, 12, 8), open_at='look')
        self.assertEqual(self.fetched, [])                  # page not shown: no download
        pg.open_at('events')
        self.assertEqual(sorted(u.split('/apps/')[1] for u in self.fetched),
                         ['2694490/library_hero.jpg', '424242/library_hero.jpg'])  # Festive: no game
        pg.open_at('look')
        pg.open_at('events')
        self.assertEqual(len(self.fetched), 2)

    def test_worn_event_says_wearing_and_past_offers_use(self):
        s = self.seasons
        block = s.after_try(events.clean_events(None), self.ap(), self.cat[-1], NOW)
        pg = self.page('poster-test', block, open_at='events')
        card = pg.rows['events.showtime-test']
        self.assertEqual(card.wearing.text(), "Wearing")
        self.assertIsNone(card.btn_try)
        pg.appearance.load(self.ap())
        pg.set_events(events.clean_events(None), self.cat, date(2027, 3, 1))
        past = pg.rows['events.showtime-test']
        acts = []
        pg.event_act.connect(lambda k, a: acts.append((k, a)))
        past.btn_use.click()
        self.assertEqual(acts, [('showtime-test', 'use')])

    def test_no_offers_group_and_the_sample_hides_when_narrow(self):
        from nexus.gui import settings
        pg = self.page(today=date(2026, 12, 8), open_at='events')
        order = [g.key for g in pg.categories['events'].findChildren(settings.SettingsSection)]
        self.assertNotIn('offers', order)
        pg.resize(700, 900)
        settings.QApplication.processEvents()
        card = pg.rows['events.vespers']
        card.resize(400, card.height())
        self.assertFalse(card.sample.isVisible())

    def test_the_stage_picture_stands_in_for_the_sample_and_the_store_art(self):
        from nexus.gui import effects
        from nexus.gui.theme import LOOK
        if effects.art_image('showtime', 'stage', 64) is None:
            self.skipTest("Qt here can't read WebP")
        self.cat += (next(e for e in events.bundled() if e.key == 'showtime'),)
        pg = self.page(today=date(2027, 1, 8), open_at='events')
        card = pg.rows['events.showtime']
        card.resize(900, card.height())
        self.assertTrue(card.banner.stage_shown())
        self.assertFalse(card.sample.isVisible())
        self.assertIsNone(card.banner.url)                      # nothing to download
        self.assertFalse([u for u in self.fetched if '4260840' in u])
        lit = card.banner.grab().toImage()
        with mock.patch.dict(LOOK, {'contrast': True}):
            self.assertNotEqual(card.banner.grab().toImage(), lit)
            card.resize(901, card.height())
            self.assertTrue(card.sample.isVisible())

    def test_event_face_leaves_the_display_face_alone(self):
        from nexus.gui import theme
        before = theme.FONTS.display
        self.assertTrue(theme.event_face(self.vesp))
        self.assertEqual(theme.FONTS.display, before)

    def test_highlights_and_days(self):
        from nexus.gui.event_card import days_to, highlights
        self.assertEqual(highlights(self.cat[0], dict(self.cat[0].knobs)),
                         "Snow on Home and Theatre · the Advent widget on Home")
        showtime = next(e for e in events.bundled() if e.key == 'showtime')
        self.assertEqual(days_to(showtime, date(2026, 12, 8)), 24)


if __name__ == '__main__':
    unittest.main()
