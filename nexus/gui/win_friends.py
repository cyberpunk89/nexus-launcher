"""Steam friends on the window: who owns a game, who is playing now."""

from nexus import smart


class FriendsMixin:
    """Part of MainWindow (nexus/gui/window.py), which mixes it in; `self` is
    the window."""

    # ---- Steam friends (w-81) ----
    def _friends_of(self, g: dict):
        """g['friends']: the public friends who own it, most played first."""
        ids = FRIENDS.owner_ids_of(g)
        if ids:
            g['friends'] = ids
        else:
            g.pop('friends', None)

    def _load_friends(self):
        """What the CLI knows of your Steam friends (it asks Steam itself
        when its copy is stale), kept 5 minutes; only with Show friends on."""
        if not self.config.get('friends_enabled'):
            FRIENDS.reset()
            if self._chip == 'friends':
                self._set_chip('all')
            self._drop_together()
            self._sync_presence()
            return
        self._friends_loading = True          # before: a memo answers right here
        cli_json(FRIENDS_ARGS, self._friends_done, 90000, ttl=300)

    def _reload_friends(self):
        """Ask again, past both memos (Settings saved, Retry on Home)."""
        _CLI_MEMO.pop(tuple(FRIENDS_ARGS), None)
        _CLI_MEMO.pop(tuple(PRESENCE_ARGS), None)
        self._load_friends()

    @staticmethod
    def _older_answer(data) -> bool:
        """A memo of the plain call can be older than what presence already
        brought: keep the newer one (who plays what, its time)."""
        if not isinstance(data, dict) or not FRIENDS.data:
            return False
        new, cur = _ts(data.get('updated')), _ts(FRIENDS.data.get('updated'))
        return new is not None and cur is not None and new < cur \
            and data.get('me') == FRIENDS.data.get('me')

    def _friends_done(self, data, _err):
        self._friends_loading = False
        if not self._older_answer(data):
            FRIENDS.set_answer(data)          # None (it failed): the last answer stays
        if data is not None and not FRIENDS.usable():
            if self._chip == 'friends':
                self._set_chip('all')
            self._drop_together()
        self._sync_presence()

    def _drop_together(self):
        """Friends are off or unusable: a Play together filter (in use, or
        restored and waiting) goes back to Any status."""
        if str(self._smart_want or '').startswith(smart.FRIENDS_KEY):
            self._smart_want = None
            self._save_library_state()
        if str(self.filter.currentData() or '').startswith(smart.FRIENDS_KEY):
            self._clear_filter()

    def _friends_changed(self):
        """New friends data: who owns what, the chip, badges and tooltips,
        Home's Friends playing now and Theatre's row and drawer."""
        for g in getattr(self, '_games', None) or ():
            self._friends_of(g)
        self._store_chips()
        self.apply_filter()
        for v in (self.library, self.home, getattr(self, 'homeview', None)):
            if v is not None:
                v.refresh_friends()
        if hasattr(self, 'dashboard'):
            self.dash_update('friends')
        if hasattr(self, 'theatre'):
            self._feed_theatre_friends()
            self.theatre.refresh_friends()

    # ---- who is playing now (w-82) ----
    def _presence_wanted(self) -> bool:
        """Presence is asked only while it is on screen: desktop Home, or
        Theatre's Home tab (a game page over it counts), with the window
        active. Never with a refused key or a private friends list (asking
        again can't help), nor without Steam set up (Game-db friends alone,
        w-84, have no presence)."""
        if not self.config.get('friends_enabled') or not FRIENDS.usable() \
                or FRIENDS.error_kind() in ('bad-key', 'private-list', 'no-key', 'no-account'):
            return False
        if not self.isActiveWindow() or self.isMinimized():
            return False
        if self._theatre:
            return self.theatre.tabs.current() == 'home'
        return self.current() == self.HOME

    def _sync_presence(self, *_):
        """Home came up or went away (a page, a tab, Theatre, the window's
        focus): start or stop the presence timer; ask now when the last
        answer is over a minute old."""
        self._sync_home_feed()
        timer = getattr(self, '_presence_timer', None)
        if timer is None:
            return                            # still being built
        if not self._presence_wanted():
            timer.stop()
            return
        self.dash_update('friends')           # stale presence leaves at once
        self._feed_theatre_friends()
        if not timer.isActive():
            timer.start()
        age = FRIENDS.age()
        if age is None or age > PRESENCE_AGE:
            self._ask_presence()

    def _home_feed(self):
        return getattr(getattr(self, 'dashboard', None), 'feed', None)

    def _sync_home_feed(self):
        """Home's clock (midnight, hour) runs only while desktop Home shows:
        not on another page, in Theatre or minimised (w-138). `isVisible()`
        stays true while minimised, so the window state decides."""
        feed = self._home_feed()
        if feed is not None:
            feed.set_live(not self._theatre and self.current() == self.HOME
                          and not self.isMinimized())

    def _poke_home(self, *events):
        feed = self._home_feed()
        if feed is not None:
            feed.poke(*events)

    def _presence_tick(self):
        if not self._presence_wanted():
            self._presence_timer.stop()
            return
        self._ask_presence()

    def _ask_presence(self):
        if getattr(self, '_friends_loading', False):
            return                            # the plain call brings presence too
        cli_json(PRESENCE_ARGS, self._presence_done, 60000, ttl=55)

    def _presence_done(self, data, _err):
        if not self._older_answer(data):
            FRIENDS.set_answer(data)
        # Minutes moved on even when nobody changed game.
        self.dash_update('friends')
        self._feed_theatre_friends()
        if not self._presence_wanted():
            self._presence_timer.stop()

    def _feed_theatre_friends(self):
        """Theatre's Friends playing now row (only while Theatre is on)."""
        th = getattr(self, 'theatre', None)
        if th is None or not self._theatre:
            return
        th.set_friends(playing_now(self._games))


# Siblings, imported last: they import this module too, and every use
# below is inside a method, so the cycle resolves at call time.
from .friends import (_ts, FRIENDS, FRIENDS_ARGS, playing_now, PRESENCE_AGE,  # noqa: E402
    PRESENCE_ARGS)
from .jobs import _CLI_MEMO, cli_json  # noqa: E402
