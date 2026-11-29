"""Updating a Linux git clone of Nexus in place (w-168; nexus.updates has
the git side). Two steps, both run by the app's Update button:

  --update-prepare     a job: is this a clean clone at a release tag or on
                       main, `git fetch --tags`, the new release's Python and
                       PyQt6 floors. Emits `update-ready` {version, sha,
                       mode}; changes nothing in the tree.
  --update-apply SHA   a detached process the window starts as it quits: waits
                       until no window listens, switches the clone to SHA,
                       checks the new copy imports, restarts the background
                       agent (only when its unit is enabled and active) and
                       starts the window again. If the new copy doesn't import
                       or its window doesn't come up, it switches back and
                       starts the old one. Settings' "Go back" runs it with
                       the previous commit. The outcome goes to
                       updates.STATE for the next start's toast.

Everything --update-apply needs is imported before the checkout: after it,
the files under this process belong to another version, so it only runs
subprocesses."""

import subprocess
import sys
import time

from nexus import features, instance, platform, updates

from . import agent
from .common import emit_event

POLL = 0.5          # seconds between looks at the window socket
WAIT = 60           # for the old window to go
WATCH = 10          # for the new window to come up


def cmd_update_prepare() -> None:
    """Check and fetch, never switch. Exit 1 with "[!] <reason>" when this
    copy can't update itself or the release can't run here."""
    copy = updates.git_copy()
    if not copy['ok']:
        print(f"[!] {copy['reason']}")
        sys.exit(1)
    rel = updates.check(force=True)     # never the daily cache or [updates] check alone
    if rel.get('state') != 'available':
        print("[!] " + {'current': "Nexus is up to date: no newer release to update to.",
                        'off': "Update checks are off ([updates] check = false)."}.get(
            rel.get('state'), "Couldn't check for the new release. Are you online?"))
        sys.exit(1)
    print(f"[1/2] Getting Nexus {rel['version']} from GitHub")
    try:
        target = updates.git_target(copy, rel)
    except updates.UpdateError as e:
        print(f"[!] {e}")
        sys.exit(1)
    why = updates.floors_unmet(updates.ROOT, target['sha'])
    if why:
        print(f"[!] {why}")
        sys.exit(1)
    print(f"[2/2] Ready: {target['ref']} ({target['sha'][:12]})")
    emit_event('update-ready', {'version': target['version'] or rel['version'],
                                'sha': target['sha'], 'mode': copy['mode']})
    sys.exit(0)


def _restart_agent() -> bool:
    """Restart the background agent so it runs the new code, only when its
    systemd unit is enabled and active (the unit runs bin/nexus-cli, so it
    stays valid). True only when it was restarted."""
    if not features.has('systemd_agent'):
        return False
    state = [agent._systemctl(cmd, agent.UNIT_NAME) for cmd in ('is-enabled', 'is-active')]
    if [(r.stdout.strip() if r is not None else '') for r in state] != ['enabled', 'active']:
        return False
    r = agent._systemctl('restart', agent.UNIT_NAME)
    ok = r is not None and r.returncode == 0
    print("  Restarted the background agent." if ok else
          "  [!] Couldn't restart the background agent.")
    return ok


def _start_window(root) -> tuple[bool, str]:
    """Start the window from `root` and watch it for WATCH seconds: (True, '')
    once it listens, or while it is still starting; (False, why) when it
    exits with no window listening."""
    argv = [sys.executable, str(root / 'bin' / 'nexus')]
    try:
        updates.GIT_LOG.parent.mkdir(parents=True, exist_ok=True)
        with open(updates.GIT_LOG, 'ab') as log:
            proc = platform.spawn_detached(argv, stdout=log, stderr=subprocess.STDOUT)
    except OSError as e:
        return False, f"it couldn't be started ({e})"
    for _ in range(int(WATCH / POLL)):
        if instance.window_running():
            return True, ''
        code = proc.poll()
        if code is not None:
            if instance.window_running():
                return True, ''
            return False, f"its window exited with code {code} (see {updates.GIT_LOG})"
        time.sleep(POLL)
    return True, ''


def _abort(why: str) -> None:
    """Stop before anything changed: the last switch and Go back stay."""
    updates.record_outcome('failed', why)
    print(f"[!] {why}")
    sys.exit(1)


def cmd_update_apply(sha: str) -> None:
    """Switch this clone to `sha` (an update, or Go back) once no window is
    left, then start Nexus; back to where it was if the new one won't start.
    The outcome is saved before a window starts, so that window reads it."""
    root = updates.ROOT
    for _ in range(int(WAIT / POLL)):
        if not instance.window_running():
            break
        time.sleep(POLL)
    else:
        _abort("Nexus didn't close, so nothing was changed.")
    copy = updates.git_copy()
    if not copy['ok']:
        _abort(copy['reason'])
    previous = {k: copy[k] for k in ('sha', 'ref', 'version')}
    try:
        target = updates.describe(root, sha)
    except updates.UpdateError as e:
        _abort(str(e))
    if target['sha'] == previous['sha']:
        _abort(f"Nexus {target['version']} is what this copy has already.")
    why = updates.floors_unmet(root, target['sha'])     # Go back, or long after prepare
    if why:
        _abort(why)
    back_before = updates.read_state().get('back')
    print(f"[1/3] Switching to {target['ref']} ({target['sha'][:12]})")
    updates.save_state(previous, target, 'switching')
    try:
        updates.switch_to(root, target['sha'])
    except updates.UpdateError as e:
        updates.save_state(previous, target, 'failed', f"{e} Nothing was changed.",
                           back=back_before)
        print(f"[!] {e} Nothing was changed.")
        sys.exit(1)
    print(f"[2/3] Checking Nexus {target['version']} can start")
    ok, why = updates.probe(root, sys.executable, target['version'])
    restarted = False
    if ok:
        restarted = _restart_agent()
        newer = updates.parse(target['version']) > updates.parse(previous['version'])
        updates.save_state(previous, target, 'updated' if newer else 'went-back')
        print(f"[3/3] Starting Nexus {target['version']}")
        ok, why = _start_window(root)
        if ok:
            sys.exit(0)
    print(f"[!] Nexus {target['version']} didn't start: {why}. Going back to {previous['ref']}.")
    try:
        updates.switch_to(root, previous['sha'])
    except updates.UpdateError as e:
        updates.save_state(previous, target, 'failed',
                           f"Nexus {target['version']} didn't start ({why}), and going back "
                           f"failed too: {e}", back=back_before)
        sys.exit(1)
    back, back_why = updates.probe(root, sys.executable, previous['version'])
    if not back:
        print(f"  [!] Nexus {previous['version']} doesn't import either: {back_why}")
    updates.save_state(previous, target, 'rolled-back', why, back=back_before)
    if restarted:                           # only if it runs the new code now
        _restart_agent()
    _start_window(root)
    sys.exit(1)
