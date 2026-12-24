"""Settings, Accounts and keys: the stores, Steam friends, Game-db and the keys."""

import os
import re

from PyQt6.QtCore import Qt, QUrl
from PyQt6.QtGui import QDesktopServices
from PyQt6.QtWidgets import QLineEdit, QPushButton

from nexus import gamedb, localdeals

from .accounts import friends_problem, friends_status_text
from . import accounts
from .settings_controls import SettingRow, SettingsCategory, Switch


SGDB_KEY_URL = 'https://www.steamgriddb.com/profile/preferences/api'
STEAM_KEY_URL = 'https://steamcommunity.com/dev/apikey'
STEAM_PRIVACY_URL = 'https://steamcommunity.com/my/edit/settings'
STEAM_KEY_ENV = 'STEAM_WEB_API_KEY'
ITAD_KEY_ENV = 'ITAD_API_KEY'
STEAM_KEY_RE = re.compile(r'^[0-9A-Fa-f]{32}$')
STEAMID_RE = re.compile(r'^7656119\d{10}$')


class AccountsCategory(SettingsCategory):
    """Accounts and keys (w-237): a hub of account cards, or one account's
    sub-page (`view`: its header, then its own groups and Advanced rows).
    The rows stay this one category's, under the same keys; a search shows
    them in place like any other category's."""

    def __init__(self, *a):
        super().__init__(*a)
        self.view = ''                          # '' = the hub; else an account key
        self.hub = AccountsHub()
        self.header = AccountHeader()
        self.lay.insertWidget(1, self.header)  # under the title, above the groups
        self.lay.insertWidget(1, self.hub)
        self.header.hide()

    def account_of(self, row: str | None) -> str:
        """The account a row (short key) lives under ('' = none)."""
        if not row:
            return ''
        if row in accounts.BY_KEY:              # an account itself
            return row
        if row in accounts.ADV_OWNER:
            return accounts.ADV_OWNER[row]
        for sec in self.groups:
            if any(r.key.split('.', 1)[-1] == row for r in sec.rows):
                return accounts.account_of_group(sec.key) or ''
        return ''

    def _owner(self, row: SettingRow) -> str:
        short = row.key.split('.', 1)[-1]
        if short in accounts.ADV_OWNER:
            return accounts.ADV_OWNER[short]
        sec = next((s for s in self.groups if row in s.rows), None)
        return accounts.account_of_group(sec.key) if sec is not None else ''

    def filter(self, q: str) -> int:
        n = super().filter(q)
        view = '' if q else self.view
        acct = accounts.BY_KEY.get(view)
        self.hub.setVisible(not q and acct is None)
        self.header.setVisible(acct is not None)
        head = self.lay.itemAt(0).layout()     # the title: a sub-page has its crumb instead
        for i in range(head.count()):
            w = head.itemAt(i).widget()
            if w is not None:
                w.setVisible(acct is None)
        single = acct is not None and len(acct.groups) == 1
        for sec in self.groups:                 # the header speaks for a lone group
            for w in sec.head_widgets:
                w.setVisible(not single)
            sec.desc.setVisible(bool(sec.desc.text()) and not single)
        if q:
            return n
        for sec in self.groups:                 # the hub: cards only; a sub-page: its groups
            if acct is None or sec.key not in acct.groups:
                sec.hide()
        # Advanced: none on the hub; a sub-page keeps its own account's rows.
        for row in self.adv_body.rows:
            row.set_match(row._match and self._owner(row) == view)
        more = sum(1 for r in self.adv_body.rows if r.available and r._match)
        self.adv_body.relayout()
        self.adv.setVisible(more > 0)
        self.adv.set_summary(f"{more} more")
        return n

    def desc_of(self, key: str) -> str:
        acct = accounts.BY_KEY[key]
        if acct.desc:
            return acct.desc
        sec = next((s for s in self.groups if s.key == acct.groups[0]), None)
        return sec.desc.text() if sec is not None else ''


SESSIONS_NOTE = ("What you play in Nexus, with the store and title, goes to Game-db, where "
                 "your group sees it.")
LIBRARY_NOTE = ("Once a day, the Epic, GOG and Amazon games Heroic says you own, so Game-db "
                "can fill in their game pages here too.")
TOKEN_NOTE = "Kept in config.toml, readable only by you; data is cached 45 minutes."
FRIENDS_DESC = ("What your friends play and own, on Home, game pages and the Library. Nexus "
                "only reads what Steam already shows; nothing about you is sent anywhere.")
FRIENDS_KEY_NOTE = ("Free from Steam; any domain name works, such as localhost. Kept in "
                    "config.toml, readable only by you.")
GOG_DESC = ("Your GOG games, without Heroic: Nexus signs in to GOG itself and lists the games "
            "you own with Show owned.")
GOG_OPEN_NOTE = "Sign in on GOG's page in your browser. It ends on a blank page."
GOG_CODE_NOTE = ("Paste that blank page's whole address (or the code after code=), then "
                 "Connect. The sign-in is kept in its own file, readable only by you.")
EPIC_DESC = ("Your Epic games, without Heroic: Nexus signs in to Epic itself and lists the games "
             "you own with Show owned. Nexus uses the same sign-in method as Heroic and "
             "legendary. Epic doesn't support it officially.")
EPIC_OPEN_NOTE = "Sign in on Epic's page in your browser. It ends on a page of text with a code."
EPIC_CODE_NOTE = ("Paste that whole page (or just the code after authorizationCode), then "
                  "Connect. The sign-in is kept in its own file, readable only by you.")
# The store accounts of Settings > Accounts (one StoreAccount each). `status`, `sign_in`,
# `sign_out`: the CLI calls (the page never asks the store; the code goes on stdin).
# `sync`: a job the window follows (it asks the row's status again when it ends).
# `url`: the sign-in page's address, from the CLI when it's a call.
STORE_ACCOUNTS = (
    {'key': 'gog', 'label': "GOG", 'desc': GOG_DESC, 'open_note': GOG_OPEN_NOTE,
     'code_note': GOG_CODE_NOTE, 'code_label': "Code from GOG",
     'placeholder': "https://embed.gog.com/on_login_success?\u2026",
     'words': "gog galaxy account sign in login owned games store",
     'status': ['--store-status', 'gog', '--json'],
     'sign_in': ['--store-sign-in', 'gog', '--json'],
     'sign_out': ['--store-sign-out', 'gog', '--json'],
     'sync': ['--store-sync', 'gog'], 'job': True,
     'url': ['--store-sign-in-url', 'gog', '--json'], 'reading': "Reading your GOG games"},
    {'key': 'epic', 'label': "Epic Games", 'desc': EPIC_DESC, 'open_note': EPIC_OPEN_NOTE,
     'code_note': EPIC_CODE_NOTE, 'code_label': "Code from Epic",
     'placeholder': '{"authorizationCode": "\u2026"}',
     'words': "epic games account sign in login owned games store legendary",
     'status': ['--store-status', 'epic', '--json'],
     'sign_in': ['--store-sign-in', 'epic', '--json'],
     'sign_out': ['--store-sign-out', 'epic', '--json'],
     'sync': ['--store-sync', 'epic'], 'job': True,
     'url': ['--store-sign-in-url', 'epic', '--json'], 'reading': "Reading your Epic games"},
)


def store_status_text(st: dict | None, err: str = '', label: str = "GOG") -> str:
    """A store account row's line, from the CLI's --*-status."""
    if st is None:
        return f"Couldn't read the {label} sign-in: {err}" if err else "Looking\u2026"
    if not st.get('signed_in'):
        return "Not signed in."
    n = st.get('count') or 0
    line = f"Signed in: {n} game{'s' if n != 1 else ''}"
    when = accounts._when(st['synced_at']) if st.get('synced_at') else None
    return line + (f", read {when}." if when else ", not read yet.")


FRIENDS_PRIVACY_NOTE = ("Friends show what they own only when their game details are public "
                        "on Steam (\u201cfriends only\u201d counts as private). If Steam won't "
                        "list your friends, make your own friends list public too.")


def gamedb_friends_text(data: dict | None) -> str:
    """The Game-db friends row (w-84, receive-only): who shares with you,
    and that you share nothing; Nexus never offers to share."""
    n = ((data or {}).get('gamedb') or {}).get('count') or 0
    who = f"{n} {'person shares' if n == 1 else 'people share'} their library with you" \
        if n else "Nobody shares their library with you yet"
    return f"{who} \u00b7 You share: nothing"


def token_note(scopes) -> str:
    """The token row's description: what this token may do, as Game-db's
    v2/meta last said (meta.json; None = not asked yet)."""
    if scopes is None:
        return TOKEN_NOTE
    can = [what for scope, what in ((gamedb.SCOPE_SESSIONS, "upload play sessions"),
                                    (gamedb.SCOPE_LIBRARY, "send your library"))
           if scope in scopes]
    return ("Can read" + ''.join(f", {c}" for c in can[:-1])
            + (f" and {can[-1]}" if can else " only") + ". " + TOKEN_NOTE)


class StoreAccount:
    """One store's rows in Settings > Accounts (GOG, Epic: w-201, w-228).
    Signed out: the code field; signed in: what the CLI last read, Sync now
    and Sign out. The page never asks the store; the code reaches the CLI's
    sign-in on stdin. Its slots are bound methods of this object, and every
    answer may arrive after the page is gone (RuntimeError: ignored)."""

    def __init__(self, page, cat, spec: dict):
        self.page, self.spec = page, spec
        self.last, self.last_err = None, ''     # the CLI's last status answer (the card's)
        label = spec['label']
        sec = page._group(cat, spec['key'], label, 'library', spec['desc'], config_backed=False)
        words, key = spec['words'], spec['key']
        self.sync = QPushButton("Sync now")
        self.sync.setToolTip(f"Reads the games your {label} account owns now")
        self.sync.clicked.connect(self.do_sync)
        self.status_row = page._row(sec, f"{label} account", "Not signed in.", self.sync,
                                    keywords=words + " sync refresh status", key=f'{key}_account')
        sign_in = QPushButton(f"Open {label} sign-in")
        sign_in.setToolTip(f"Opens {label}'s sign-in page in the browser")
        sign_in.clicked.connect(self.open_sign_in)
        self.open_row = page._row(sec, f"Sign in to {label}", spec['open_note'], sign_in,
                                  keywords=words + " browser page", key=f'{key}_open')
        self.code = page._secret(QLineEdit())
        self.code.setPlaceholderText(spec['placeholder'])
        self.code.returnPressed.connect(self.connect_code)
        self.connect = QPushButton("Connect")
        self.connect.clicked.connect(self.connect_code)
        self.code_row = page._field_row(sec, spec['code_label'], spec['code_note'], self.code,
                                        extra=(self.connect,),
                                        keywords=words + " code paste connect",
                                        key=f'{key}_code')
        self.out = QPushButton("Sign out")
        self.out.clicked.connect(self.sign_out)
        self.out_row = page._row(sec, f"Sign out of {label}", "Forgets the sign-in and the "
                                 "game list on this PC.", self.out,
                                 keywords=words + " sign out log out forget",
                                 key=f'{key}_sign_out')
        self.show(False)

    def show(self, signed_in: bool, paste: bool | None = None):
        """Signed out (or refused): the code row; signed in: status and
        Sign out. `paste` shows the code row as well (sign in again)."""
        self.status_row.set_available(signed_in)
        self.out_row.set_available(signed_in)
        paste = not signed_in if paste is None else paste
        self.open_row.set_available(paste)
        self.code_row.set_available(paste)

    def open_sign_in(self):
        cli_json(self.spec['url'], self.open_url)

    def open_url(self, data, err):
        url = str((data or {}).get('url') or '')
        if url.startswith('https://'):
            QDesktopServices.openUrl(QUrl(url))

    def status(self):
        cli_json(self.spec['status'], self.status_done)

    def status_done(self, data, err):
        st = accounts.store_status(self.spec['key'], self.spec['label'], data, err)
        problem = (data or {}).get('error') or {}
        again = problem.get('kind') == 'auth'
        try:                                    # ran out: the card's words, not "Signed in"
            self.status_row.set_description(
                st.line if again else store_status_text(data, err, self.spec['label']))
        except RuntimeError:                    # the page is gone
            return
        signed_in = bool(data and data.get('signed_in'))
        self.status_row.set_error(problem.get('message') if problem else None)
        self.sync.setEnabled(signed_in and not again)
        self.show(signed_in, paste=True if again else None)
        self.last, self.last_err = data, err or ''
        self.page._sync_accounts()

    def connect_code(self):
        code = self.code.text().strip()
        if not code:
            return
        self.code.clear()                       # never kept in the page
        self.connect.setEnabled(False)
        self.code_row.set_error(None)
        self.code_row.set_note("Signing in\u2026")
        cli_json(self.spec['sign_in'], self.signed_in, stdin=code.encode())

    def signed_in(self, data, err):
        try:
            self.connect.setEnabled(True)
        except RuntimeError:                    # the page is gone
            return
        self.code_row.set_note(None)
        if not data or not data.get('signed_in'):
            label = self.spec['label']
            self.code_row.set_error(err or f"{label} didn't take that code. Open {label} "
                                           "sign-in and try again.")
            return
        self.show(True)
        self.status_row.set_description(f"Signed in. {self.spec['reading']}\u2026")
        self.status_row.set_error(None)
        self.last, self.last_err = {'signed_in': True, 'reading': True}, ''   # till the read ends
        self.page._sync_accounts()
        self.do_sync()

    def do_sync(self):
        self.page.request.emit(list(self.spec['sync']), self.spec['reading'], False, 'task')

    def sign_out(self):
        cli_json(self.spec['sign_out'], self.signed_out)

    def signed_out(self, data, err):
        try:
            self.status_done({'signed_in': False} if data is not None else None, err)
        except RuntimeError:
            return
        if data is not None:
            cli_cache_clear()
            self.page.library_stale.emit()      # the window reloads the Library


class AccountsMixin:
    """SettingsPage's Accounts and keys."""

    def _build_accounts(self):
        cat = self._add_category('accounts', "Accounts and keys", 'link', 'aurora',
                                 "The stores you sign in to, and the services and keys "
                                 "Nexus uses: Game-db, SteamGridDB, Steam and your Steam "
                                 "friends.", AccountsCategory)
        self._friends_data = None               # the last --friends answer, for its card
        self._friends_err = ''                  # and why the last one failed
        cat.hub.details.connect(self._open_account)
        cat.hub.action.connect(self._account_action)
        cat.header.back.connect(self._accounts_back)
        sec = self._group(cat, 'gamedb', "Game-db", 'deals',
                          "Wishlist deals, upcoming releases and your backlog, from your "
                          "Game-db account.")
        adv = cat.adv_body
        self.gdb_enabled = Switch()
        self._row(sec, "Deals page", "Show it in the top bar.", self.gdb_enabled,
                  keywords="wishlist releases backlog", key='deals')
        self.gdb_url = QLineEdit()
        self.gdb_url.setPlaceholderText(gamedb.EXAMPLE_URL)
        self._field_row(sec, "Address", "", self.gdb_url, keywords="url server game-db",
                        key='gamedb_url')
        self.gdb_token = self._secret(QLineEdit())
        self.gdb_token.setPlaceholderText("gdb_…")
        get = QPushButton("Create one")
        get.setToolTip("Opens your Game-db account page in the browser")
        get.clicked.connect(self._open_gamedb_account)
        self.gdb_token_row = self._field_row(
            sec, "Desktop app token", TOKEN_NOTE, self.gdb_token, extra=(get,),
            keywords="key scope game-db", key='gamedb_token')
        self.gdb_games = Switch()
        self.gdb_games_row = self._row(
            sec, "Game details from Game-db", "", self.gdb_games,
            keywords="protondb howlongtobeat hltb igdb reviews early access", key='gamedb_games')
        self.gdb_sessions = Switch()
        self.gdb_sessions_row = self._row(
            sec, "Upload play sessions", SESSIONS_NOTE, self.gdb_sessions,
            keywords="play time history upload share group", key='sessions')
        self.gdb_library = Switch()
        self.gdb_library_row = self._row(
            sec, "Send my Heroic library", LIBRARY_NOTE, self.gdb_library,
            keywords="epic gog amazon heroic library igdb upload", key='heroic_library')
        self.gdb_other = Switch()
        self.gdb_other_row = self._row(
            adv, "Include games not from a store", "Repacks and other games too, as their "
            "title only: never a folder or a repack name.", self.gdb_other,
            keywords="repack play sessions upload game-db", key='sessions_other')
        self.gdb_sessions.toggled.connect(self.gdb_other.setEnabled)
        self.gdb_device = QLineEdit()
        self.gdb_device.setMaxLength(64)
        self.gdb_device.setPlaceholderText(gamedb.device_label())
        self._field_row(adv, "This PC's name", "How Game-db lists this Nexus on its account "
                        "page.", self.gdb_device, keywords="device hostname game-db",
                        key='device')
        # Play time back to the stores (w-261): opt-in, one switch each.
        sec = self._group(cat, 'store_time', "Play time for the stores", 'clock',
                          "After you play a game installed from Epic or GOG, tell the store "
                          "how long, so it shows there too.")
        self.epic_time = Switch()
        self._row(sec, "Send play time to Epic", "Only for games installed from your Epic "
                  "account. Sent when you close the game, or later if you're offline.",
                  self.epic_time, keywords="epic games playtime hours sync",
                  key='epic_playtime')
        self.gog_time = Switch()
        self._row(sec, "Send play time to GOG", "Only for games installed from your GOG "
                  "account. Sent when you close the game, or later if you're offline.",
                  self.gog_time, keywords="gog galaxy playtime hours sync", key='gog_playtime')
        sec = self._group(cat, 'sgdb', "SteamGridDB", 'image',
                          "Covers, heroes and logos for every game.")
        self.key = self._secret(QLineEdit())
        self.key.setPlaceholderText("not set")
        get = QPushButton("Get a key")
        get.setToolTip("Opens SteamGridDB's API page (free, needs an account)")
        get.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(SGDB_KEY_URL)))
        self._field_row(sec, "SteamGridDB API key", "Free from your SteamGridDB preferences. With a "
                        "key, game and folder names are sent to SteamGridDB to find covers.",
                        self.key, extra=(get,), keywords="sgdb token artwork", key='sgdb_key')
        sec = self._group(cat, 'steam', "Steam", 'steam')
        self.account = QLineEdit()
        self.account.setPlaceholderText("last signed in")
        self._field_row(sec, "Steam account", "Whose Steam gets the shortcuts. Leave empty for "
                        "the last one signed in.", self.account, keywords="profile user",
                        key='steam_account')
        sec = self._group(cat, 'itad', "Deals without Game-db", 'deals',
                          "With a Steam account on this PC, Deals shows your Steam wishlist "
                          "and what is on sale, with no Game-db.")
        self.itad_key = self._secret(QLineEdit())
        self.itad_key.setPlaceholderText("not set")
        get = QPushButton("Get a key")
        get.setToolTip("Opens IsThereAnyDeal's apps page (free, needs an account there)")
        get.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(localdeals.ITAD_KEY_URL)))
        self._field_row(sec, "IsThereAnyDeal key", "Optional. Adds the lowest price a game has "
                        "had, from IsThereAnyDeal. Game ids go to isthereanydeal.com; your "
                        "wishlist stays here.", self.itad_key, extra=(get,),
                        keywords="itad historical low deals wishlist price", key='itad_key')
        self._build_stores(cat)
        self._build_friends(cat)

    def _build_stores(self, cat):
        """Store accounts without Heroic (w-201 GOG, w-228 Epic): one
        StoreAccount per STORE_ACCOUNTS row. Each also answers to its old
        attribute names (gog_code, gog_sync, ...)."""
        self.stores = {}
        for spec in STORE_ACCOUNTS:
            acct = StoreAccount(self, cat, spec)
            self.stores[spec['key']] = acct
            for name in ('sync', 'status_row', 'open_row', 'code', 'connect', 'code_row',
                         'out', 'out_row'):
                setattr(self, f"{spec['key']}_{name}", getattr(acct, name))

    def _stores_status(self):
        for acct in self.stores.values():
            acct.status()

    def store_refresh(self, args):
        """The window: a --store-sync STORE job finished (that row reads again)."""
        acct = self.stores.get(args[0]) if args else None
        if acct is not None:
            acct.status()

    # ---- the accounts hub and sub-pages (w-237) ----
    def _account_statuses(self) -> dict:
        """Each account's card, from what the page already knows (nothing is asked)."""
        return accounts.all_statuses(
            [(k, a.spec['label'], a.last, a.last_err) for k, a in self.stores.items()],
            (self.gdb_enabled.isChecked(), bool(self.gdb_url.text().strip()),
             bool(self.gdb_token.text().strip() or os.environ.get('NEXUS_GAMEDB_TOKEN'))),
            bool(self.key.text().strip()),
            (self._friends_data, self.fr_enabled.isChecked(), self._friends_have_key(),
             '' if self._friends_data else self._friends_err))

    def _sync_accounts(self):
        """Cards, an open sub-page's header, the nav dot and Overview, now."""
        if not hasattr(self, 'fr_enabled'):      # still building
            return
        cat = self.categories['accounts']
        sts = self._account_statuses()
        seen = (sts, cat.view)
        if seen != getattr(self, '_accounts_seen', None):   # a keystroke elsewhere changes nothing
            self._accounts_seen = seen
            cat.hub.set_statuses(sts)
            if cat.view in sts:
                cat.header.set_status(sts[cat.view])
            dot = getattr(self, 'accounts_dot', None)
            if dot is not None:
                dot.setVisible(bool(accounts.needs(sts)))
        self._refresh_overview()

    def _open_account(self, key: str):
        """A card's Details: that account's sub-page."""
        if self.open_at('accounts', key):
            self.categories['accounts'].header.crumb.setFocus(Qt.FocusReason.OtherFocusReason)

    def _accounts_back(self):
        """The crumb: the hub, on the card it came from."""
        cat = self.categories['accounts']
        key = cat.view
        self.open_at('accounts')
        card = cat.hub.cards.get(key)
        if card is not None:
            card.more.setFocus(Qt.FocusReason.OtherFocusReason)

    def _account_action(self, key: str, verb: str):
        """A card's button: sync a store, refresh friends, or open the row that sees to it."""
        if verb == 'sync' and key in self.stores:
            self.stores[key].do_sync()
        elif verb == 'refresh':
            self._friends_refresh()
        else:
            st = self._account_statuses().get(key)
            self.open_at('accounts', (st.fix_row if st else None) or key)

    def _build_friends(self, cat):
        """Steam friends (w-80): the key, whose friends, and what the CLI last
        found. The page never asks Steam; Refresh now runs `--friends`."""
        sec = self._group(cat, 'friends', "Steam friends", 'friends', FRIENDS_DESC)
        words = "friends social who owns play together playing now steam"
        self.fr_enabled = Switch()
        self.fr_enabled_row = self._row(
            sec, "Show friends", "Needs a Steam Web API key.", self.fr_enabled,
            keywords=words, key='friends')
        self.fr_key = self._secret(QLineEdit())
        self.fr_key.setPlaceholderText("not set")
        get = QPushButton("Get a key")
        get.setToolTip("Opens Steam's Web API key page (free, needs a Steam account)")
        get.clicked.connect(self._open_steam_key_page)
        self.fr_key_row = self._field_row(
            sec, "Steam Web API key", FRIENDS_KEY_NOTE, self.fr_key, extra=(get,),
            keywords=words + " web api key token", key='steam_web_api_key')
        self.fr_whose_row = self._row(
            sec, "Whose friends", "The Steam account above.", None,
            keywords=words + " account profile steamid", key='friends_whose')
        self.fr_refresh = QPushButton("Refresh now")
        self.fr_refresh.setToolTip("Asks Steam for your friends now")
        self.fr_refresh.clicked.connect(self._friends_refresh)
        self.fr_status_row = self._row(
            sec, "Friends found", "Add a key to see your friends.", self.fr_refresh,
            keywords=words + " refresh status public private", key='friends_status')
        # w-84: Game-db friends, receive-only. No control: Nexus never offers
        # a share switch. Shown only once an answer carries Game-db friends.
        self.fr_gamedb_row = self._row(
            sec, "Game-db friends", gamedb_friends_text(None), None,
            keywords=words + " gamedb game-db share library grants", key='friends_gamedb')
        self.fr_gamedb_row.set_available(False)
        privacy = QPushButton("Privacy on Steam")
        privacy.setToolTip("Opens your Steam privacy settings in the browser")
        privacy.clicked.connect(self._open_steam_privacy)
        self._row(sec, "Who Nexus can see", FRIENDS_PRIVACY_NOTE, privacy,
                  keywords=words + " private public game details friends list privacy",
                  key='friends_privacy')
        self.fr_steamid = QLineEdit()
        self.fr_steamid.setMaxLength(17)
        self.fr_steamid.setPlaceholderText("the Steam account above")
        self._field_row(cat.adv_body, "Whose friends (SteamID64)", "17 digits, 7656119\u2026 "
                        "Leave empty for the Steam account above.", self.fr_steamid,
                        keywords=words + " steamid64 account", key='friends_steamid')
        self.fr_key.textChanged.connect(self._friends_key_changed)

    def _open_steam_key_page(self):
        QDesktopServices.openUrl(QUrl(STEAM_KEY_URL))

    def _open_steam_privacy(self):
        QDesktopServices.openUrl(QUrl(STEAM_PRIVACY_URL))

    def _friends_steam_key(self) -> bool:
        return bool(self.fr_key.text().strip() or os.environ.get(STEAM_KEY_ENV))

    def _friends_have_key(self) -> bool:
        """Can friends be asked for: a Steam key, or Game-db friends live
        (cache-only check, w-84)."""
        return self._friends_steam_key() or gamedb.friends_live()

    def _friends_key_changed(self, *_):
        """Show friends and Refresh now wait for a key (or Game-db friends)."""
        have, steam = self._friends_have_key(), self._friends_steam_key()
        self.fr_enabled.setEnabled(have)
        self.fr_enabled_row.set_description(
            "" if steam else "Steam friends need a Steam Web API key." if have
            else "Needs a Steam Web API key.")
        self.fr_refresh.setEnabled(have)

    def _friends_status(self, refresh: bool = False):
        """Ask the CLI (in the background, never Steam from here) what it has;
        `refresh` makes it ask Steam now."""
        if not self._friends_have_key():
            self.fr_status_row.set_description("Add a key to see your friends.")
            return
        self.fr_refresh.setEnabled(False)
        self.fr_status_row.set_description("Asking Steam\u2026" if refresh else "Looking\u2026")
        self.fr_status_row.set_error(None)
        self.fr_status_row.set_note(None)
        args = ['--friends', *(['--refresh'] if refresh else []), '--json']
        cli_json(args, self._friends_done, 120000 if refresh else 60000)

    def _friends_refresh(self):
        self.commit()                           # a key typed but not yet saved
        if self.fr_key in self._invalid:
            return
        self._friends_status(refresh=True)

    def _friends_done(self, data, err):
        try:
            self.fr_refresh.setEnabled(self._friends_have_key())
        except RuntimeError:                    # the page is gone
            return
        FRIENDS.set_answer(data)                # the game page and Library see it too
        if data:
            self._friends_data = data           # the Steam card (w-237)
        self._friends_err = '' if data else (err or "no answer")
        if data:
            acct = data.get('account') or {}
            who = acct.get('persona') or data.get('me')
            if acct.get('source') == 'config' and data.get('me'):
                self.fr_whose_row.set_description(f"SteamID64 {data['me']} (set under Advanced).")
            elif who:
                self.fr_whose_row.set_description(f"{who}, the Steam account above.")
            else:
                self.fr_whose_row.set_description("No Steam account found on this PC.")
        self.fr_status_row.set_description(friends_status_text(data, err))
        error, note = friends_problem(data)
        if (error or note) and data and data.get('gamedb') and \
                (data.get('error') or {}).get('kind') == 'no-key':
            error, note = None, None            # Game-db friends need no Steam key
        self.fr_status_row.set_error(error)
        self.fr_status_row.set_note(note)
        live = (data or {}).get('gamedb')
        self.fr_gamedb_row.set_available(bool(live))
        if live:
            self.fr_gamedb_row.set_description(gamedb_friends_text(data))
            gerr = live.get('error') or {}
            self.fr_gamedb_row.set_note(gerr.get('message') or None)
        self._sync_accounts()

    def _open_gamedb_account(self):
        try:
            if not self.gdb_url.text().strip():
                raise gamedb.GameDbError('config', "Enter your Game-db address first")
            page = gamedb.account_url(self.gdb_url.text())
        except gamedb.GameDbError as e:
            self.row_of[self.gdb_url].set_error(str(e))
            return
        QDesktopServices.openUrl(QUrl(page))


# Siblings, imported last: they import this module too, and every use
# below is inside a function, so the cycle resolves at call time.
from .accounts_view import AccountHeader, AccountsHub  # noqa: E402
from .friends import FRIENDS  # noqa: E402
from .jobs import cli_cache_clear, cli_json  # noqa: E402
from .widgets import label  # noqa: E402
