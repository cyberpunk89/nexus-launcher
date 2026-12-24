"""Game-db in the window, offscreen: the Settings rows that follow what the
server offers and what the token may do (meta.json, never the network), and
the release status chips on Deals > Upcoming and the Home upcoming tile."""

import time
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

import tests.sandbox  # noqa: E402,F401  (HOME -> a temp dir; before any nexus import)

try:
    from test_gui_layout import nx
except ImportError:             # run as tests.<module>
    from tests.test_gui_layout import nx

from nexus import freebies, gamedb  # noqa: E402
from tests.patching import patch_gui  # noqa: E402

if nx is not None:
    from nexus.gui import dashboard, deals, settings as gsettings
    from PyQt6.QtWidgets import QLabel, QPushButton

NOW = datetime.now(timezone.utc)


def day(offset: int) -> str:
    return (NOW + timedelta(days=offset)).strftime('%Y-%m-%dT00:00:00.000Z')


def text_of(d: str) -> str:
    """Steam's text for a concrete day ('5 Mar, 2027')."""
    t = datetime.fromisoformat(d.replace('Z', '+00:00'))
    return f"{t.day} {t.strftime('%b')}, {t.year}"


def upcoming_row(appid, offset, **kw):
    rel = day(offset)
    return {'appid': appid, 'title': f'Game {appid}', 'headerImage': None,
            'releaseDate': rel, 'releaseDateText': text_of(rel), 'countdown': None,
            'owned': False, 'protonTier': None,
            'steamUrl': f'https://store.steampowered.com/app/{appid}', **kw}


# The same rows from a Game-db with the additive status fields, and from an
# older one without them.
NEW_SERVER = {'schema': 1, 'wishlist': [], 'upcoming': [
    upcoming_row(1, 30, status='early_access', previousDate=None, pcDate=None),
    upcoming_row(2, 60, status=None, previousDate=day(10), pcDate=day(90)),
    upcoming_row(3, 20, status='cancelled', previousDate=None, pcDate=None),
    upcoming_row(4, -3, status=None, previousDate=None, pcDate=None),
    upcoming_row(5, 40, status=None, previousDate=None, pcDate=None)]}
OLD_SERVER = {'schema': 1, 'wishlist': [], 'upcoming': [
    {k: v for k, v in r.items() if k not in gamedb.STATUS_FIELDS}
    for r in NEW_SERVER['upcoming']]}


@unittest.skipIf(nx is None, "PyQt6 not available")
class TokenNote(unittest.TestCase):
    def test_says_what_the_token_may_do(self):
        self.assertEqual(gsettings.token_note(None), gsettings.TOKEN_NOTE)
        self.assertTrue(gsettings.token_note(['read']).startswith("Can read only."))
        self.assertTrue(gsettings.token_note(['read', 'write:sessions']).startswith(
            "Can read and upload play sessions."))
        self.assertTrue(gsettings.token_note(
            ['read', 'write:sessions', 'write:library']).startswith(
            "Can read, upload play sessions and send your library."))

    def test_settings_page_reads_meta_json_only(self):
        with mock.patch.object(gamedb, 'token_scopes', return_value=['read']) as scopes, \
                mock.patch.object(gamedb, '_request') as net:
            page = nx.SettingsPage()
            self.addCleanup(page.deleteLater)
            page.load()
        scopes.assert_called()
        net.assert_not_called()
        self.assertIn("Can read only", page.gdb_token_row.desc.text())



@unittest.skipIf(nx is None, "PyQt6 not available")
class UploadRows(unittest.TestCase):
    def setUp(self):
        self.saved = []                 # nothing reaches the sandbox's config.toml
        p = mock.patch.object(gsettings, 'save_config', self.saved.append)
        p.start()
        self.addCleanup(p.stop)

    def page(self, status, scopes=('read',)):
        with mock.patch.object(gamedb, 'write_status', return_value=status), \
                mock.patch.object(gamedb, 'token_scopes', return_value=list(scopes)):
            page = nx.SettingsPage()
            self.addCleanup(page.deleteLater)
            page.load()
        return page

    def test_hidden_when_the_server_cannot_take_sessions(self):
        page = self.page('unavailable')
        self.assertFalse(page.gdb_sessions_row.available)
        self.assertFalse(page.gdb_other_row.available)

    def test_shown_while_unknown_and_off_by_default(self):
        page = self.page('unknown')
        self.assertTrue(page.gdb_sessions_row.available)
        self.assertFalse(page.gdb_sessions.isChecked())
        self.assertFalse(page.gdb_other.isChecked())
        self.assertFalse(page.gdb_other.isEnabled())        # only with sessions on
        page.gdb_sessions.setChecked(True)
        self.assertTrue(page.gdb_other.isEnabled())

    def test_read_only_token_gets_the_hint(self):
        page = self.page('read_only')
        self.assertTrue(page.gdb_sessions_row.available)
        self.assertIn("can only read", page.gdb_sessions_row.desc.text())
        self.assertIn("Upload play sessions", page.gdb_sessions_row.desc.text())
        page = self.page('ok', ('read', 'write:sessions'))
        self.assertNotIn("can only read", page.gdb_sessions_row.desc.text())

    def test_switches_save_on_their_own(self):
        """The game details switch, the upload switches and the PC name each
        save when changed (the first two didn't before w-45)."""
        page = self.page('ok', ('read', 'write:sessions'))
        page.gdb_sessions.setChecked(True)
        page.gdb_other.setChecked(True)
        page.gdb_games.setChecked(False)
        keys = set().union(*self.saved)
        self.assertTrue({('gamedb', 'upload_sessions'), ('gamedb', 'upload_other'),
                         ('gamedb', 'games')} <= keys, keys)



@unittest.skipIf(nx is None, "PyQt6 not available")
class ReleaseChips(unittest.TestCase):
    """w-44: release status chips on Deals > Upcoming and the Home tile."""

    def chips(self, data):
        return {g['appid']: [t for t, _r in gamedb.release_chips(g)]
                for g in gamedb.upcoming(data)}

    def test_each_status_and_nothing_from_an_old_server(self):
        got = self.chips(NEW_SERVER)
        pc = datetime.fromisoformat(day(90).replace('Z', '+00:00'))
        self.assertEqual(got[1], ["Early access"])
        self.assertEqual(got[2][0], "Delayed")
        self.assertTrue(got[2][1].startswith(f"PC {pc.day} {pc.strftime('%b')}"))
        self.assertEqual(got[3], ["Cancelled"])
        self.assertEqual(got[4], ["Out now"])
        self.assertEqual(got[5], [])
        self.assertEqual(self.chips(OLD_SERVER), {1: [], 2: [], 3: [], 4: [], 5: []})

    def test_out_now_only_for_14_days_and_not_before_the_pc_date(self):
        old = {'schema': 1, 'upcoming': [upcoming_row(9, -20, status=None)]}
        self.assertEqual(self.chips(old)[9], [])
        later = {'schema': 1, 'upcoming': [upcoming_row(9, -2, pcDate=day(30))]}
        self.assertNotIn("Out now", self.chips(later)[9])
        vague = upcoming_row(9, -2, status=None)
        vague['releaseDateText'] = 'Q4 2026'
        self.assertNotIn("Out now", self.chips({'upcoming': [vague]})[9])

    def cards(self, data):
        out = {}
        for g in gamedb.upcoming(data):
            card = deals.DealCard(g, 'upcoming', None, set())
            self.addCleanup(card.deleteLater)
            out[g['appid']] = card
        return out

    def texts(self, w):
        return {lab.text() for lab in w.findChildren(QLabel) if not lab.isHidden()}

    def test_deal_cards(self):
        cards = self.cards(NEW_SERVER)
        self.assertIn("Early access", self.texts(cards[1]))
        self.assertTrue({"Delayed"} <= self.texts(cards[2]))
        self.assertIn("Cancelled", self.texts(cards[3]))
        self.assertTrue(cards[3].property('dimmed'))
        self.assertFalse(cards[1].property('dimmed'))
        self.assertIn("Out now", self.texts(cards[4]))
        for card in self.cards(OLD_SERVER).values():
            t = self.texts(card)
            self.assertFalse(t & {"Early access", "Delayed", "Cancelled", "Out now"}, t)
            self.assertFalse(card.property('dimmed'))

    def home_tile(self, data, size='small'):
        page = mock.Mock(_loaded=True, error=None)
        page._data.return_value = data
        page._base.return_value = None
        hub = mock.Mock(config={'gamedb_enabled': True}, dealspage=page)
        w = dashboard.DealsWidget()
        self.addCleanup(w.deleteLater)
        w.size_ = size
        w.fill(hub)
        return w

    def test_home_wishlist_card_says_the_status_in_the_why(self):
        """w-163: the Wishlist card's why line carries Early access, Delayed and
        Out now (it was a pill each on the Upcoming card); a cancelled game
        is not on Home."""
        t = self.texts(self.home_tile(NEW_SERVER))
        self.assertTrue({"Out in 30 days · early access", "Out in 60 days · delayed",
                         "Out now"} <= t, t)
        self.assertFalse([x for x in t if 'ancel' in x], t)
        self.assertNotIn("Out in 20 days", t)
        old = self.texts(self.home_tile(OLD_SERVER))
        self.assertFalse([x for x in old if 'early' in x or 'delayed' in x], old)
        self.assertIn("Out in 30 days", old)


if __name__ == '__main__':
    unittest.main()


def free_item(id, title, store='epic', worth='$14.99', days=2, **kw):
    return {'id': id, 'title': title, 'store': store, 'stores': [store],
            'store_label': freebies.LABEL[store], 'worth': worth, 'image': None,
            'url': f'https://www.gamerpower.com/open/{id}',
            'ends_at': None if days is None else time.time() + days * 86400 + 600, **kw}


FREE = {'items': [free_item(1, 'Epic One'), free_item(2, 'Steam Two', 'steam', None, 5),
                  free_item(3, 'Gog Three', 'gog', '$9.99', None)],
        'fetched_at': time.time(), 'stale': False, 'error': None,
        'services': list(freebies.SERVICES), 'attribution': freebies.SITE}


@unittest.skipIf(nx is None, "PyQt6 not available")
class DealsFree(unittest.TestCase):
    """w-191: Deals > Free, from nexus-cli --freebies --json."""

    def page(self, state=None, free=FREE, gamedb_on=True):
        self.prefs = mock.Mock(deals_state=dict(state or {}))
        self.calls = []

        def fake(args, cb, *_a):
            self.calls.append(args)
            if '--freebies' in args:
                cb(free, None if free is not None else 'boom')
            else:
                cb({'configured': False}, None)
        p = patch_gui('cli_json', fake)
        p.start()
        self.addCleanup(p.stop)
        page = deals.DealsPage(self.prefs)
        self.addCleanup(page.deleteLater)
        page.set_gamedb(gamedb_on)
        page.show_section('free')
        page.refresh()
        return page

    def texts(self, w):
        return {lab.text() for lab in w.findChildren(QLabel) if not lab.isHidden()}

    def test_free_cards_show_store_worth_countdown_claim(self):
        d = self.page()
        self.assertIn('--freebies', [a for c in self.calls for a in c])
        cards = {c.item['id']: c for c in d._cards}
        self.assertEqual(sorted(cards), [1, 2, 3])
        epic = cards[1]
        self.assertEqual(epic.kind, 'free')
        self.assertEqual(epic.art.top_left, [("Epic", 'accent')])
        self.assertEqual(epic.art.top_right, [("Free", 'success')])
        self.assertEqual(epic.art.bottom_left, [("ends in 2d", 'glass')])
        t = self.texts(epic)
        self.assertIn("Free", t)
        self.assertIn("<s>$14.99</s>", t)
        self.assertEqual(epic.claim.text(), "Claim")
        self.assertEqual(epic.primary, 'https://www.gamerpower.com/open/1')
        self.assertEqual(cards[3].art.bottom_left, [])             # no end given
        self.assertNotIn("<s>None</s>", self.texts(cards[2]))      # no worth: no struck price
        opened = []
        with mock.patch.object(deals.QDesktopServices, 'openUrl',
                               side_effect=lambda u: opened.append(u.toString())):
            epic.claim.click()
        self.assertEqual(opened, ['https://www.gamerpower.com/open/1'])

    def test_free_is_grouped_by_store(self):
        """w-200: a heading per store, in My services order, each over its
        own grid; unticking a store drops its group."""
        d = self.page()
        heads = lambda: [lab.text() for lab in d.findChildren(QLabel)    # noqa: E731
                         if lab.objectName() == 'StoreHeading' and not lab.isHidden()]
        stores = [g['store'] for g in FREE['items']]
        want = [f"{freebies.LABEL[s]} · {stores.count(s)}"
                for s in freebies.SERVICES if s in stores]
        self.assertEqual(heads(), want)
        self.assertEqual(len(d._grids), len(want))
        self.assertEqual([[c.item['id'] for c in g._cards] for g in d._grids],
                         [[g['id'] for g in FREE['items'] if g['store'] == s]
                          for s in freebies.SERVICES if s in stores])

    def test_chips_filter_and_persist_in_deals_state(self):
        d = self.page()
        chips = {b.text(): b for b in d.sub_host.findChildren(QPushButton) if not b.isHidden()}
        self.assertEqual(list(chips), ["Epic", "Steam", "GOG", "itch.io", "DRM-free"])
        self.assertTrue(all(b.isChecked() for b in chips.values()))
        chips["Epic"].click()
        self.assertEqual(sorted(c.item['id'] for c in d._cards), [2, 3])
        self.assertEqual(self.prefs.deals_state['services'], ['steam', 'gog', 'itch', 'drmfree'])
        self.prefs.save.assert_called()
        again = self.page(self.prefs.deals_state)               # a restart
        self.assertEqual(sorted(c.item['id'] for c in again._cards), [2, 3])
        on = {b.text(): b.isChecked() for b in again.sub_host.findChildren(QPushButton)
              if not b.isHidden()}
        self.assertFalse(on["Epic"])

    def test_old_deals_state_without_services_loads(self):
        d = self.page({'section': 'upcoming', 'filter': 'sale', 'sort': 'best'})
        self.assertEqual(d._services, list(freebies.SERVICES))
        d = self.page({'services': 'junk', 'free_seen': 'junk'})
        self.assertEqual(d._services, list(freebies.SERVICES))
        self.assertEqual(sorted(c.item['id'] for c in d._cards), [1, 2, 3])

    def test_old_cached_list_is_asked_for_again(self):
        d = self.page()
        n = lambda: sum('--freebies' in c for c in self.calls)       # noqa: E731
        d.refresh()
        self.assertEqual(n(), 1)                                      # fresh: no second call
        d.free_res = {**d.free_res, 'fetched_at': time.time() - 3 * 3600}
        d.refresh()
        self.assertEqual(n(), 2)                                      # past the CLI's 2 h

    def test_chips_are_found_by_service_key(self):
        d = self.page()
        keys = [b.property('service') for b in d.sub_host.findChildren(QPushButton)
                if b.property('service') and not b.isHidden()]
        self.assertEqual(keys, list(freebies.SERVICES))

    def test_attribution_link_under_grid(self):
        d = self.page()
        link = d.attribution
        self.assertEqual(link.text(), "Giveaways via GamerPower.com")
        self.assertFalse(link.isHidden())
        opened = []
        with mock.patch.object(deals.QDesktopServices, 'openUrl',
                               side_effect=lambda u: opened.append(u.toString())):
            link.click()
        self.assertEqual(opened, ['https://www.gamerpower.com'])

    def test_empty_state_and_outage_banner(self):
        d = self.page(free={**FREE, 'items': []})
        self.assertEqual(d._cards, [])
        self.assertIn("No free games on your services right now", self.texts(d.scroll.widget()))
        down = {**FREE, 'stale': True, 'error': {'message': 'GamerPower is down'}}
        d = self.page(free=down)
        self.assertFalse(d.banner.isHidden())
        self.assertIn("GamerPower is down", d.banner.text())
        self.assertEqual(len(d._cards), 3)                      # the last list stays

    def test_badge_counts_unseen_free_on_services(self):
        d = self.page(gamedb_on=False)
        counts = []
        d.counts.connect(counts.append)
        d.emit_counts()
        self.assertEqual(counts[-1], 3)                         # none looked at yet
        self.assertEqual(d.seg._badges['free'].text(), "3")     # the Free tab: what is on offer
        d._toggle_service('epic')                               # unticked: not counted
        self.assertEqual(counts[-1], 2)
        d.show()                                                # looking at Free sees them
        self.addCleanup(d.hide)
        self.assertEqual(counts[-1], 0)
        self.assertEqual(self.prefs.deals_state['free_seen'], [2, 3])
        self.assertEqual(d.seg._badges['free'].text(), "2")
        d.hide()
        d.free_res = {**FREE, 'items': FREE['items'] + [free_item(4, 'New Four', 'steam')]}
        d._free_changed()                                       # one new on a ticked service
        self.assertEqual(counts[-1], 1)
        d.free_res = {**FREE, 'items': [free_item(4, 'New Four', 'steam')]}   # the rest ended
        d.show()
        self.assertEqual(self.prefs.deals_state['free_seen'], [4])            # pruned to live ids
        self.assertEqual(counts[-1], 0)

    def test_gamedb_sections_add_to_the_count(self):
        d = self.page()
        counts = []
        d.counts.connect(counts.append)
        d.res = {'configured': True, 'summary': {'radar': {'onSaleCount': 4}, 'wishlist': []}}
        d.emit_counts()
        self.assertEqual(counts[-1], 4 + 3)
