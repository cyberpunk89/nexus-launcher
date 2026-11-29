"""The newer Nexus release, from the moment a check finds it until it is
installed (w-72). The start-up toast can go; Health's row and Settings'
About row show this one state and act through Updater.act().

On the installed Windows edition (updates.in_app) Update downloads the
Setup exe in a CLI job (`--update-fetch`, checked against the release's
SHA256SUMS, shown in Activity too), then "Restart to update" runs it with
no window (updates.install_argv) and quits; the installer starts Nexus
again (nexus.iss /RELAUNCH). A portable zip copy and a source checkout
keep the link the toast always had.

On Linux (has('git_update')) a clean git clone at a release tag or on main
(the check's 'git', updates.git_copy) updates from git (w-168): Update (after
asking, while work is running) runs `--update-prepare` as a job (fetch,
the new release's PyQt6/Python floors; nothing changes yet), then starts
`--update-apply <sha>` detached and quits; that process switches the clone
once the window is gone, restarts the agent and starts Nexus again, or goes
back if the new copy won't start. go_back() runs it with the previous
commit (Settings' "Go back"). Any other Linux copy keeps the link, with the
reason it can't update itself."""

from pathlib import Path

from PyQt6.QtCore import pyqtSignal, QObject, QUrl
from PyQt6.QtGui import QDesktopServices

from nexus import paths as NX, platform, updates

from .common import CLI


class Updater(QObject):
    changed = pyqtSignal()

    def __init__(self, win):
        super().__init__(win)
        self.win = win
        self.rel: dict | None = None    # updates.available(): version, url, page, installer, sums
        self.state = ''                 # '', available, downloading, ready, failed
        self.detail = ''
        self.path = ''                  # the checked Setup exe, once ready
        self.sha = ''
        self.job = None
        self.in_app = updates.in_app()

    def offer(self, rel: dict | None):
        """A check's answer. The same version keeps whatever is under way."""
        if not rel:
            return
        if self.rel and self.rel.get('version') == rel.get('version') and self.state:
            return
        self.rel, self.state, self.detail, self.path = dict(rel), 'available', '', ''
        self.changed.emit()

    @property
    def git(self) -> dict:
        """The check's git_copy() on Linux ({} elsewhere, or not asked)."""
        return {} if self.in_app else updates.git_info(self.rel)

    def view(self) -> dict | None:
        """What the rows show: {version, title, detail, button, enabled,
        progress ((n, total) or None)}; None when there's nothing newer."""
        if not self.rel:
            return None
        v = self.rel['version']
        if self.git.get('ok'):
            return self._git_view(v)
        if not self.in_app:
            setup = self.rel['url'].endswith('.exe')
            why = self.git.get('reason')
            return {'version': v, 'title': f"Nexus {v} is available",
                    'detail': "Download the installer and run it over this copy." if setup else
                              f"Can't update in place: {why} See the release page." if why else
                              "See the release page for what's new and how to get it.",
                    'button': "Installer" if setup else "Release page", 'enabled': True,
                    'progress': None}
        job = self.job if self.state == 'downloading' else None
        detail, button = {
            'available': ("Nexus downloads it in the background, checks it and asks to "
                          "restart.", "Update"),
            'downloading': ((job.detail if job and job.detail else "Starting the download…"),
                            "Downloading…"),
            'ready': ("Downloaded and checked. Nexus closes, updates and opens again.",
                      "Restart to update"),
            'failed': (self.detail or "The download failed.", "Try again"),
        }[self.state]
        return {'version': v, 'title': f"Nexus {v} is available", 'detail': detail,
                'button': button, 'enabled': self.state != 'downloading',
                'progress': job.progress if job else None}

    def _git_view(self, v: str) -> dict:
        detail, button = {
            'available': ("Nexus gets it from GitHub, checks it can run here, then closes "
                          "and opens again on the new version.", f"Update to {v}"),
            'preparing': ("Getting the release from GitHub…", "Updating…"),
            'restarting': ("Nexus closes, updates and opens again.", "Restarting…"),
            'failed': (self.detail or "The update failed.", "Try again"),
        }[self.state]
        return {'version': v, 'title': f"Nexus {v} is available", 'detail': detail,
                'button': button, 'enabled': self.state in ('available', 'failed'),
                'progress': None}

    def act(self):
        """The button (Health, Settings, the toast)."""
        if not self.rel:
            return
        if self.git.get('ok'):
            if self.state in ('available', 'failed'):
                self._ask(f"Update to Nexus {self.rel['version']}?", "Update anyway",
                          self.prepare)
        elif not self.in_app:
            QDesktopServices.openUrl(QUrl(self.rel['url']))
        elif self.state == 'ready':
            self.restart()
        elif self.state != 'downloading':
            self.download()

    def download(self):
        from .jobs import Job
        self.state, self.detail = 'downloading', ''
        self.job = Job([*CLI, '--update-fetch'], f"Downloading Nexus {self.rel['version']}",
                       None, 'tool')
        self.job.changed.connect(self.changed)
        self.job.done.connect(self._fetched)
        self.win.jobs.submit(self.job)
        self.changed.emit()

    def _fetched(self, _code):
        job = self.job
        ready = job.events.get('update-ready') or {}
        v = self.rel['version']
        if job.state == 'done' and ready.get('path'):
            self.state, self.path, self.sha = 'ready', ready['path'], ready.get('sha256', '')
            self.win.toast(f"Nexus {v} is ready to install.", 'success',
                           ("Restart to update", self.act), 12000)
        elif job.state == 'cancelled':
            self.state = 'available'
        else:
            self.state = 'failed'
            self.detail = (job.detail or '').removeprefix('[!] ') or "The download failed."
            self.win.toast(f"Couldn't download Nexus {v}: {self.detail}", 'error',
                           ("Try again", self.act), 12000)
        self.changed.emit()

    def restart(self):
        """Check the download once more, then run it and quit; with work
        still going (jobs, games waiting for Steam) ask first."""
        reasons = self.win._quit_reasons()
        if reasons:
            self.win.confirm("Restart to update?", "\n\n".join(reasons), "Update anyway",
                             self._verify)
        else:
            self._verify()

    def _verify(self):
        from .jobs import in_thread
        path, want = self.path, self.sha
        in_thread(lambda: Path(path).is_file() and (not want or updates.sha256(path) == want),
                  self._install)

    def _install(self, ok, err):
        if not ok:
            self.state, self.path = 'failed', ''
            self.detail = "The downloaded installer changed or went missing. Download it again."
            self.changed.emit()
            self.win.toast(self.detail, 'error', ("Download again", self.act), 12000)
            return
        try:
            platform.spawn_detached(updates.install_argv(self.path))
        except OSError as e:
            self.state, self.detail = 'failed', f"Couldn't start the installer ({e})."
            self.changed.emit()
            self.win.toast(self.detail, 'error')
            return
        self.win.quit_after_jobs()

    # ---- Linux: a git clone (w-168) ----

    def _ask(self, title: str, yes: str, then, always: str = ''):
        """`then()` at once, or after asking when work is running (or when
        `always` has something to say)."""
        reasons = self.win._quit_reasons()
        if reasons or always:
            self.win.confirm(title, "\n\n".join([*([always] if always else []), *reasons]),
                             yes, then)
        else:
            then()

    def prepare(self):
        """--update-prepare as a job: fetch and check, nothing switched yet."""
        from .jobs import Job
        self.state, self.detail = 'preparing', ''
        self.job = Job([*CLI, '--update-prepare'], f"Getting Nexus {self.rel['version']}",
                       None, 'tool')
        self.job.changed.connect(self.changed)
        self.job.done.connect(self._prepared)
        self.win.jobs.submit(self.job)
        self.changed.emit()

    def _prepared(self, _code):
        job = self.job
        ready = job.events.get('update-ready') or {}
        v = self.rel['version']
        if job.state == 'done' and ready.get('sha'):
            self._apply(ready['sha'])
        elif job.state == 'cancelled':
            self.state = 'available'
        else:
            self.state = 'failed'
            self.detail = (job.detail or '').removeprefix('[!] ') or "The update failed."
            self.win.toast(f"Couldn't update to Nexus {v}: {self.detail}", 'error',
                           ("Try again", self.act), 12000)
        self.changed.emit()

    def _apply(self, sha: str):
        """Start `--update-apply sha` on its own (it outlives this window,
        waits for it to go and switches the clone), then quit."""
        try:
            updates.GIT_LOG.parent.mkdir(parents=True, exist_ok=True)
            with open(updates.GIT_LOG, 'ab') as log:
                platform.spawn_detached([*NX.cli_command(True), '--update-apply', sha],
                                        stdout=log, stderr=log)
        except OSError as e:
            self.state, self.detail = 'failed', f"Couldn't start the update ({e})."
            self.changed.emit()
            self.win.toast(self.detail, 'error')
            return
        self.state = 'restarting'
        self.changed.emit()
        self.win.quit_after_jobs()

    def go_back(self):
        """Settings' "Go back to <previous>": the same switch, to the copy
        this one updated from."""
        prev = updates.go_back_offer()
        if not prev:
            return
        self._ask(f"Go back to Nexus {prev.get('version') or prev.get('ref')}?", "Go back",
                  lambda: self._apply(prev['sha']),
                  always="Nexus closes, switches back to that version and opens again.")
