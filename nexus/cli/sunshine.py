"""Sunshine (game streaming): one apps.json entry per game."""

import contextlib
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

from nexus import appimage, features, paths as NX, platform

from .common import atomic_write, backup_file, CLI_BIN, LOG_DIR, make_slug, STEAM_ROOT


SUNSHINE_APPS = Path.home() / '.config/sunshine/apps.json'
SUNSHINE_ART = NX.DATA_DIR / 'sunshine'
# The store launch URLs a Sunshine entry can call (Epic's is Windows-only).
SUNSHINE_URL_RE = re.compile(r'^(steam|heroic)://[\w/.?=&-]+$')


def _cli_command() -> str:
    """How Sunshine should call us: the nexus-cli on PATH, else this repo's
    (an AppImage: its own, whatever is on PATH)."""
    if appimage.image():
        return str(CLI_BIN)
    return shutil.which(f'nexus-cli{platform.SUFFIX}') or str(CLI_BIN)


def _sunshine_marker(g: dict) -> tuple[str, str]:
    """The option and value that identify our entry for a game inside its
    command line."""
    if g.get('source', 'nexus') == 'nexus':
        return '--launch', g['slug']
    return '--open-url', g['launcher']


def _has_option(cmd, opt: str, value: str) -> bool:
    """`opt value` as two whole words of a shell command line ('--launch foo'
    must not match '--launch foo-bar')."""
    try:
        toks = shlex.split(cmd) if isinstance(cmd, str) else []
    except ValueError:
        return False
    return any(a == opt and b == value for a, b in zip(toks, toks[1:]))


def _sunshine_png(g: dict) -> str | None:
    """Sunshine's box art must be a PNG: convert the game's cover once (Qt's
    image reader, else ImageMagick). None when there is no local cover."""
    src = g.get('cover') or _cover_path(g.get('artwork_dir'))
    if not src or not Path(src).is_file():
        return None
    dest = SUNSHINE_ART / f"{make_slug(g['slug'])}.png"
    try:
        if dest.exists() and dest.stat().st_mtime >= Path(src).stat().st_mtime:
            return str(dest)
        dest.parent.mkdir(parents=True, exist_ok=True)
    except OSError:
        return None
    if src.lower().endswith('.png'):
        try:
            shutil.copyfile(src, dest)
            return str(dest)
        except OSError:
            return None
    try:
        from PyQt6.QtGui import QImage
        img = QImage(src)
        if not img.isNull() and img.save(str(dest), 'PNG'):
            return str(dest)
    except ImportError:
        pass
    if shutil.which('magick'):
        r = subprocess.run(['magick', src, str(dest)], capture_output=True, timeout=30)
        if r.returncode == 0 and dest.exists():
            return str(dest)
    return None


def sunshine_entry(g: dict) -> dict:
    """The apps.json entry for a library game. A repack runs in the
    foreground (`--launch … --wait`), so the stream ends when the game does;
    Steam and Heroic games are handed to their launcher (detached)."""
    entry = {'name': g.get('display_name') or g.get('name') or g['slug'],
             'auto-detach': True, 'wait-all': True, 'exit-timeout': 5,
             'exclude-global-prep-cmd': False}
    cli = shlex.quote(_cli_command())
    if g.get('source', 'nexus') == 'nexus':
        entry['cmd'] = f"{cli} --launch {shlex.quote(g['slug'])} --wait"
    else:
        entry['detached'] = [f"{cli} --open-url {shlex.quote(g['launcher'])}"]
    png = _sunshine_png(g)
    if png:
        entry['image-path'] = png
    return entry


def _sunshine_find(apps: list, g: dict) -> int | None:
    opt, value = _sunshine_marker(g)
    for i, a in enumerate(apps):
        cmds = [a.get('cmd') or ''] + list(a.get('detached') or [])
        if any(_has_option(c, opt, value) for c in cmds):
            return i
    return None


def sunshine_has(g: dict) -> bool:
    try:
        data = json.loads(SUNSHINE_APPS.read_text(encoding='utf-8'))
        return _sunshine_find(data.get('apps') or [], g) is not None
    except (OSError, ValueError, AttributeError):
        return False


def cmd_sunshine(ident: str, remove: bool = False) -> None:
    """Add (or update) / remove a game's Sunshine entry. apps.json is backed
    up first and never rewritten when it can't be parsed."""
    g = _game_by_id(ident)
    if not g:
        print(f"Unknown game {ident!r}", file=sys.stderr)
        sys.exit(1)
    if g.get('source', 'nexus') != 'nexus' and not SUNSHINE_URL_RE.match(
            g.get('launcher') or ''):
        print(f"{ident!r} has no launch URL Sunshine could use", file=sys.stderr)
        sys.exit(1)
    try:
        data = json.loads(SUNSHINE_APPS.read_text(encoding='utf-8'))
        apps = data['apps']
        if not isinstance(apps, list):
            raise ValueError("apps is not a list")
    except FileNotFoundError:
        if remove:
            print("Sunshine has no apps.json — nothing to remove.")
            return
        if not SUNSHINE_APPS.parent.is_dir():
            print("Sunshine isn't set up (no ~/.config/sunshine).", file=sys.stderr)
            sys.exit(1)
        data, apps = {'env': {}, 'apps': []}, None
        data['apps'] = apps = []
    except (OSError, ValueError, KeyError, TypeError) as e:
        print(f"Not touching {SUNSHINE_APPS}: it can't be read ({e}).", file=sys.stderr)
        sys.exit(1)
    i = _sunshine_find(apps, g)
    name = g.get('display_name') or g.get('name') or g['slug']
    if remove:
        if i is None:
            print(f"{name} isn't in Sunshine.")
            return
        apps.pop(i)
        verb = "Removed"
    else:
        new = sunshine_entry(g)
        if i is None:
            apps.append(new)
        else:
            # Keep anything the user added in Sunshine's UI (prep commands,
            # its uuid…); refresh only what Nexus owns.
            apps[i] = {**apps[i], **new}
        verb = "Updated" if i is not None else "Added"
    backup_file(SUNSHINE_APPS)
    atomic_write(SUNSHINE_APPS, json.dumps(data, indent=4) + '\n')
    prep = {'Added': 'to', 'Updated': 'in', 'Removed': 'from'}[verb]
    print(f"{verb} {name} {prep} Sunshine. Restart Sunshine "
          f"(or save any app in its web UI) for Moonlight to see the change.")


def game_has_steam_shortcut(slug: str) -> bool:
    """Read-only: does the chosen Steam profile hold a shortcut for this game?"""
    vdf, sc_path = _read_shortcuts()
    if not (vdf and sc_path and sc_path.exists()):
        return False
    data = load_shortcuts(sc_path)
    return bool(data and split_game_shortcuts(data['shortcuts'], slug)[1])


def remove_steam_shortcut(slug: str, require_steam_closed: bool = True) -> bool:
    """Remove this game's Steam shortcut(s) (see split_game_shortcuts), their
    grid art, forced compat tool and compatdata symlink. Returns True if the
    file was rewritten. Best-effort."""
    vdf, sc_path = _read_shortcuts(announce=True)
    if not (vdf and sc_path and sc_path.exists()):
        return False
    if require_steam_closed and not _wait_for_steam_closed():
        print("  [i] Skipped Steam shortcut removal (Steam running / opted out).")
        return False
    data = load_shortcuts(sc_path)
    if data is None:
        return False
    others, ours = split_game_shortcuts(data['shortcuts'], slug)
    if not ours:
        return False
    data['shortcuts'] = {str(i): e for i, e in enumerate(others)}
    if not save_shortcuts(sc_path, data):
        return False
    grid = sc_path.parent / 'grid'
    for au in (_shortcut_uid(e) for e in ours):
        for p in grid.glob(f"{au}*"):
            try:
                p.unlink()
            except OSError:
                pass
        # Native-mode cleanup: drop the forced compat tool and the
        # compatdata symlink we created for this appid.
        _write_compat_mapping(au, None)
        link = STEAM_ROOT / "steamapps" / "compatdata" / str(au)
        if link.is_symlink():
            try:
                link.unlink()
            except OSError:
                pass
    set_registry_steam_appid(slug, None)
    print(f"  Removed Steam shortcut(s) for '{slug}'.")
    return True


def launch_log_path(slug: str) -> Path:
    return LOG_DIR / f"{slug}-last-launch.log"


def _prefix_markers(entry: dict) -> set[str]:
    """The real paths a game's Wine processes carry as WINEPREFIX (umu, wine)
    or STEAM_COMPAT_DATA_PATH (proton)."""
    out = set()
    for k in ('wine_prefix', 'compatdata'):
        if entry.get(k):
            out.add(os.path.realpath(entry[k]).rstrip('/'))
    return out


def prefix_processes(markers: set[str]) -> list[int]:
    """Processes running in one of these prefixes, found by the environment
    every Wine process inherits — whatever the game's exe ends up being
    called (a launcher that starts the real game and exits included)."""
    pids, me = [], os.getpid()
    if not markers:
        return pids
    for p in platform.processes():
        if p.pid == me:
            continue
        env = p.environ()
        for k in (b'WINEPREFIX', b'STEAM_COMPAT_DATA_PATH'):
            if k in env and \
                    os.path.realpath(env[k].decode('utf-8', 'replace')).rstrip('/') in markers:
                pids.append(p.pid)
                break
    return pids


def dir_processes(install_dir: str) -> list[int]:
    """Processes whose exe sits under install_dir: how a Windows game is
    followed (no prefix there), whatever its launcher stub hands over to."""
    root = os.path.normcase(os.path.realpath(install_dir)).rstrip('\\/') + os.sep
    me = os.getpid()
    return [p.pid for p in platform.processes()
            if p.pid != me and os.path.normcase(p.exe or '').startswith(root)]


def game_processes(entry: dict) -> list[int]:
    """A game's processes: by its prefix on Linux, by its folder on Windows."""
    markers = _prefix_markers(entry)
    if markers:
        return prefix_processes(markers)
    return dir_processes(entry['install_dir']) if entry.get('install_dir') else []


def steam_shortcut_url(entry: dict) -> str | None:
    """steam://rungameid/ for a game's non-Steam shortcut (its 64-bit game
    id: the shortcut appid in the high half, 0x02000000 marking a shortcut)."""
    try:
        appid = int(entry.get('steam_appid') or 0)
    except (TypeError, ValueError):
        return None
    if appid < 0x80000000:
        return None
    return f"steam://rungameid/{(appid << 32) | 0x02000000}"


def cmd_launch_via(slug: str, via: str) -> None:
    """Whether Play starts a repack itself (launch.sh, Nexus's tracker) or
    through its Steam shortcut (Steam Input, overlay, recording, presence)."""
    entry = _require_entry(slug)
    if via == 'steam' and not steam_shortcut_url(entry):
        print(f"'{slug}' isn't in Steam yet — add it first (nexus-cli --steam {slug}).",
              file=sys.stderr)
        sys.exit(1)
    update_registry_entry(slug, launch_via='steam' if via == 'steam' else None)
    print(f"'{slug}' now launches {'through Steam' if via == 'steam' else 'from Nexus'}.")


def _launch_through_steam(slug: str, entry: dict, wait: bool) -> None:
    from nexus import steamlib
    url = steam_shortcut_url(entry)
    if not steamlib.open_url(url):
        print(f"Nothing here can open {url} (on Linux: no `steam` or `xdg-open`).",
              file=sys.stderr)
        sys.exit(1)
    touch_last_played(slug)
    print(f"Launched '{slug}' through Steam ({url}).")
    if wait:                     # Sunshine: wait for the game to show up, then to end
        deadline = time.monotonic() + 120
        while not game_processes(entry) and time.monotonic() < deadline:
            time.sleep(2)
        while game_processes(entry):
            time.sleep(5)


def _launch_store_game(slug: str, as_json: bool) -> None:
    """A game a store source installed (GOG without Heroic): its own exe,
    started detached. No tracker: the store has its own play time."""
    from nexus import sources
    hit = sources.find(slug)
    if hit is None:
        print(f"No installed game '{slug}' here", file=sys.stderr)
        sys.exit(1)
    src, game = hit
    try:
        src.launch(game)
    except OSError as e:
        print(f"Couldn't start {game.get('display_name') or slug}: {e}", file=sys.stderr)
        sys.exit(1)
    if as_json:
        print(json.dumps({'slug': slug, 'launched': True}))
    else:
        print(f"Launched '{slug}'.")


# One-run launchers (`--launch --try-env` and friends): written here, never
# into the game's folder, and overwritten by the next try run of that game.
TRY_LAUNCH_DIR = NX.CACHE_DIR / 'try-launch'


def _try_launcher(slug: str, entry: dict, prof: dict) -> str:
    """Write a launcher for this one run: the game's own launch.sh, built from
    `prof` instead of its saved profile. Nothing in the registry changes."""
    config = load_config()
    proton = resolve_game_proton(entry, config)
    path = regen_launch_sh(entry, config, proton, launch=prof,
                           path=TRY_LAUNCH_DIR / f'{slug}.sh')
    if not path:
        raise ValueError(f"'{slug}' has no launcher to vary (see --apply-launch {slug})")
    return str(path)


def cmd_launch(install_base: Path, slug: str, force: bool = False, wait: bool = False,
               try_proton: str | None = None, try_env=(), try_unset=(), try_wrapper=(),
               try_place=(), as_json: bool = False, from_steam: bool = False) -> None:
    """Start a game through its launch tracker. `try_proton`: this one run
    with another installed Proton (umu launchers read PROTONPATH from the
    environment), nothing saved — the crash helper's "Try another Proton".
    `try_env` (KEY=VALUE), `try_unset` (KEY), `try_wrapper` (one program,
    shell-quoted) and `try_place` (NAME=WHERE) vary the launch profile for
    this one run the same way: the run goes through a temporary launcher and
    nothing is saved (protongen's debug runs). `as_json`: stdout carries one
    JSON result (with `wait`, once the game has exited: exit code, duration,
    log path); `wait` + `as_json` always launches from Nexus, since a Steam
    launch has no result to give. `from_steam`: Steam's shortcut runs this
    (a game that needs its store's sign-in, w-232): never back through Steam,
    and stays until the game exits so Steam sees it running."""
    say = (lambda m: print(m, file=sys.stderr)) if as_json else print
    trying = bool(try_env or try_unset or try_wrapper or try_place)
    entry = registry_get(slug) or {}
    if not entry and slug.startswith('gog-'):
        _launch_store_game(slug, as_json)
        return
    if not force:
        from nexus import steamlib
        if slug in steamlib.running()['slugs'] or game_processes(entry):
            print(f"'{slug}' is already running (pass --force to start it again).",
                  file=sys.stderr)
            sys.exit(3)
    if features.has('launch_profiles') and entry.get('launch_base'):
        # The base profile changed since launch.sh was written (w-181).
        if ensure_launchers_current(slug, load_config()):
            entry = registry_get(slug) or entry
    wait = wait or from_steam
    if not from_steam and entry.get('launch_via') == 'steam' and steam_shortcut_url(entry) \
            and not os.environ.get('NEXUS_MANGOHUD_EXTRA') \
            and not trying and not (wait and as_json):
        # A benchmark, a try run or a scripted run that needs its result
        # (--wait --json, protongen's debug runs) runs here instead.
        _launch_through_steam(slug, entry, wait)
        return
    launcher = entry.get('launcher')
    if not launcher and not features.has('proton'):
        launcher = entry.get('exe')              # Windows: the game's exe itself...
        if 'appx' not in entry and launcher:     # (an entry from before Store apps)
            from .install_win import packaged_app
            entry['appx'] = packaged_app(Path(launcher))
            update_registry_entry(slug, appx=entry['appx'])
        if entry.get('appx'):                    # ...or a Store app, as its package
            from nexus import appx
            launcher = appx.shell_uri(entry['appx'])
    if launcher and launcher.startswith('shell:AppsFolder\\'):
        pass                                     # nothing on disk to check
    elif not launcher:
        cand = install_base / slug / 'launch.sh'
        launcher = str(cand) if cand.exists() else None
    if not launcher or not (launcher.startswith('shell:AppsFolder\\')
                            or Path(launcher).exists()):
        print(f"No launcher found for '{slug}'", file=sys.stderr)
        sys.exit(1)
    if trying:
        if not features.has('launch_profiles'):
            print("Varying the launch for one run is a Linux thing.", file=sys.stderr)
            sys.exit(1)
        try:
            prof = try_profile(entry.get('launch'), try_env, try_unset, try_wrapper,
                               try_place)
            launcher = _try_launcher(slug, {**entry, 'launcher': launcher}, prof)
        except ValueError as e:
            print(str(e), file=sys.stderr)
            sys.exit(2)
        say(f"This run only: {format_launch_options(prof)}")
    env = None
    if try_proton and not features.has('proton'):
        print("Trying another Proton is a Linux thing.", file=sys.stderr)
        sys.exit(1)
    if try_proton:
        hit = proton_by_name(try_proton)
        if not hit:
            print(f"Proton '{try_proton}' isn't installed (see --list-protons)", file=sys.stderr)
            sys.exit(1)
        try:
            umu = 'DEFAULT_PROTONPATH=' in Path(launcher).read_text(encoding='utf-8',
                                                                     errors='replace')
        except OSError:
            umu = False
        if not umu:
            print("Trying another Proton for one run needs a umu launcher (runner umu); "
                  f"set it for good with --proton {slug} {hit.parent.name} instead.",
                  file=sys.stderr)
            sys.exit(1)
        env = {**os.environ, 'PROTONPATH': str(hit.parent)}
        say(f"This run only: {hit.parent.name}.")
    # A detached tracker runs the game and times the session (play time), and
    # keeps its output where the GUI's log viewer finds it.
    out = launch_log_path(slug)
    launched = datetime.now()
    t0 = time.monotonic()

    def result(code: int | None) -> None:
        if not as_json:
            return
        res = {'slug': slug, 'exit': code, 'log': str(out), 'launcher': launcher,
               'started_at': launched.isoformat(timespec='seconds'),
               'duration_s': round(time.monotonic() - t0, 1)}
        if trying:                     # what was varied, and what actually ran
            res['try'] = {'env': [list(i.partition('=')[::2]) for i in try_env],
                          'unset': list(try_unset), 'wrappers': list(try_wrapper),
                          'place': list(try_place)}
            res['profile'] = {k: prof[k] for k in ('env', 'wrappers', 'args')}
        if try_proton:
            res['try_proton'] = try_proton
        print(json.dumps(res))
        sys.stdout.flush()

    from nexus.sources import needs_store_auth
    store_auth = needs_store_auth(entry)
    if store_auth:                     # an old log's "ready" line must not count
        out.unlink(missing_ok=True)
    tracker = platform.spawn_detached(
        [*NX.cli_command(same_python=True), '--track-session', slug, launcher], env=env)
    rc = _await_sign_in(tracker, out) if store_auth else None
    if rc is None:
        try:
            rc = tracker.wait(timeout=3)
        except subprocess.TimeoutExpired:
            rc = None      # still running — the normal case for a game
    if rc not in (None, 0):
        print(f"'{slug}' exited immediately with code {rc}. Output: {out}", file=sys.stderr)
        for line in _defender_notes(entry, launched):
            print(f"  {line}", file=sys.stderr)
        try:
            tail = out.read_text(encoding='utf-8', errors='replace').strip().splitlines()[-10:]
            for line in tail:
                print(f"  {line}", file=sys.stderr)
        except OSError:
            pass
        result(rc)
        sys.exit(1)
    say(f"Launched '{slug}' (output: {out}).")
    if wait and rc is None:             # Sunshine: the stream lasts as long as the game
        sys.stdout.flush()
        code = tracker.wait()
        result(code)
        sys.exit(code)
    result(rc if wait else None)


SIGN_IN_WAIT = 90          # seconds --launch waits for a store's sign-in (Epic retries 429s)


def _await_sign_in(tracker, out: Path, limit: float | None = None):
    """A game that needs its store's sign-in: wait until the tracker has it
    (its SIGN_IN_READY line in the launch log) or has ended (a refused
    sign-in exits 1, its reason in the log). -> the tracker's exit code, or
    None once the sign-in is there (or `limit` passed)."""
    deadline = time.monotonic() + (SIGN_IN_WAIT if limit is None else limit)
    while time.monotonic() < deadline:
        try:
            return tracker.wait(timeout=0.5)
        except subprocess.TimeoutExpired:
            pass
        try:
            if SIGN_IN_READY in out.read_text(encoding='utf-8', errors='replace'):
                return None
        except OSError:
            pass
    return None


def cmd_track_session(slug: str, launcher: str) -> None:
    """Internal (spawned by --launch): run the game, wait for it, and add the
    session's length to the registry's play time. Exits with the game's code."""
    started = datetime.now()
    touch_last_played(slug)
    out = launch_log_path(slug)
    out.parent.mkdir(parents=True, exist_ok=True)
    entry = registry_get(slug) or {}
    config = load_config()
    from nexus import presence, compat, session
    name = entry.get('display_name') or slug
    awake = presence.inhibit(f"Playing {name}") if config['keep_awake'] else None
    discord = presence.discord_presence(config['discord_client_id'], name,
                                        compat.store_appid(entry))
    notes: list[str] = []
    undo = session.enter(say=notes.append)
    watcher = _achievement_watcher(entry, name)
    try:
        rc, elapsed = _run_session(slug, launcher, out, started, notes)
    finally:
        if watcher:
            watcher.stop()
        notes = []
        session.leave(undo, say=notes.append)
        if notes:
            try:
                with open(out, 'a', encoding='utf-8') as fh:
                    fh.write('\n'.join(notes) + '\n')
            except OSError:
                pass
        if discord:
            discord.close()
        presence.release(awake)
    played = _record_session(slug, name, started, elapsed)
    backup_saves_after(slug, entry, played)
    if played:
        send_store_playtime(entry, started, started + timedelta(seconds=elapsed))
    sys.exit(rc)


def send_store_playtime(entry: dict, start: datetime, end: datetime) -> None:
    """w-261: queue the session for Epic or GOG (when that store's switch
    is on) and send the queue from a detached `--send-store-playtime`, so
    the session's end never waits on the network. Never raises."""
    try:
        from nexus import storeplaytime
        if storeplaytime.record(entry, start, end):
            platform.spawn_detached([*NX.cli_command(), '--send-store-playtime'])
    except Exception:                       # noqa: BLE001 — never spoils the session end
        pass


def backup_saves_after(slug: str, entry: dict, played: bool) -> None:
    """w-247: after a real session (history.is_session) of a game Nexus
    can back up (a Wine prefix, or a native Windows or Linux install), start
    `--backup-saves SLUG --auto` as its own detached job: it copies only
    when the saves changed and keeps the newest few, and the tracker exits
    now. [saves] auto_backup = false turns it off. Never raises."""
    if not played or not (entry.get('wine_prefix') or entry.get('platform') in ('windows', 'linux')):
        return
    try:
        if not load_config().get('auto_save_backup', True):
            return
        platform.spawn_detached([*NX.cli_command(), '--backup-saves', slug, '--auto'])
    except Exception:                       # noqa: BLE001 — a backup never spoils the session end
        pass


def _record_session(slug: str, name: str, started: datetime, elapsed: float) -> bool:
    """Add a finished run to play time and sessions.jsonl. One rule
    (history.is_session) decides for both: an immediate crash isn't play."""
    from nexus import history
    if not history.is_session(elapsed):
        return False
    # The session ends where play time stopped counting, so both use one number.
    history.record(slug, 'nexus', started, started + timedelta(seconds=elapsed), name)
    with registry_lock():
        reg = load_registry()
        e = reg['games'].get(slug)
        if e is not None:
            e['playtime_seconds'] = int(e.get('playtime_seconds') or 0) + int(elapsed)
            e['last_played'] = datetime.now().isoformat(timespec='seconds')
            save_registry(reg)
    return True


def _achievement_watcher(entry: dict, game_name: str):
    """While a repack plays: a desktop notification for every achievement
    its Steam emulator records (with the achievement's icon)."""
    from nexus import emuach, compat
    if not entry.get('wine_prefix') or not shutil.which('notify-send'):
        return None
    prefix = Path(entry['wine_prefix'])
    icons = NX.CACHE_DIR / 'achicons'

    def unlocked(a: dict):
        args = ['notify-send', '-a', 'Nexus', '-u', 'normal']
        url = a.get('icon_url') or ''
        if url.startswith('https://'):
            dest = icons / (hashlib.sha1(url.encode()).hexdigest()[:20] + '.jpg')
            try:
                if not dest.exists():
                    from nexus import net
                    net.download(url, dest, timeout=10, limit=1 << 20)
                args += ['-i', str(dest)]
            except Exception:                    # noqa: BLE001 — the text is enough
                pass
        subprocess.run(args + ['--', f"Achievement unlocked — {game_name}",
                               f"{a.get('title') or a.get('name')}"
                               + (f"\n{a['desc']}" if a.get('desc') else '')],
                       capture_output=True, timeout=10)
    w = emuach.Watcher(prefix, unlocked, STEAM_ROOT)
    appid = compat.store_appid(entry)
    if appid:                                    # warm the schema cache off the clock
        threading.Thread(target=emuach.schema, args=(appid, STEAM_ROOT), daemon=True).start()
    w.start()
    return w


# Windows: how long a launcher stub that exited cleanly may take to hand
# over to the real game before the session is over, and a Store app to
# start once Windows was asked to.
HANDOVER_GRACE = 10
APPX_GRACE = 30
APPX_RETRY = 10


def _defender_notes(entry: dict, since: datetime) -> list[str]:
    """Windows: what Defender took from the game's folder since `since`,
    the usual reason a game that installed fine won't start (a cracked DLL)."""
    if not entry.get('install_dir'):
        return []
    return [f"Windows Defender removed {d['file']} ({d['threat']}) at {d['at']}: restore or "
            f"allow it in Windows Security > Protection history"
            for d in platform.defender_detections([entry['install_dir']])
            if d['at'] >= since.isoformat(timespec='seconds')]


# Windows: CreateProcess of an exe whose manifest asks for admin (HoYo games'
# anti-cheat, ...) fails with this; Explorer shows the UAC prompt instead.
_ERROR_ELEVATION_REQUIRED = 740
_ERROR_CANCELLED = 1223


def _start_game(launcher: str, exe: bool, fh, extra=()) -> int:
    """Run the launcher and wait for it; its exit code. `extra` goes after
    it, onto the game's own command line (launch.sh passes "$@" on): a
    store's sign-in, never written anywhere. Anything that stops it
    from starting goes into the log: the tracker's own stderr goes nowhere,
    so an uncaught error would only show as "exited with code 1"."""
    cwd = Path(launcher).parent if exe else None
    extra = list(extra)
    try:
        return subprocess.run([launcher, *extra] if exe else ['bash', launcher, *extra], cwd=cwd,
                              stdout=fh, stderr=subprocess.STDOUT,
                              stdin=subprocess.DEVNULL).returncode
    except OSError as e:
        if getattr(e, 'winerror', None) != _ERROR_ELEVATION_REQUIRED:
            fh.write(f"# couldn't start {launcher}: {e}\n")
            return 1
    fh.write("# the game asks for admin rights: started through the Windows admin "
             "prompt (its output isn't logged)\n")
    fh.flush()
    try:
        return platform.run_elevated(launcher, extra, cwd=cwd).wait()
    except platform.ElevationCancelled:
        fh.write("# the admin prompt was declined, so the game didn't start\n")
        return _ERROR_CANCELLED
    except OSError as e:
        fh.write(f"# couldn't start {launcher} as admin: {e}\n")
        return 1


def _system_block() -> list[str]:
    """This machine in a few lines for the top of the launch log (Heroic
    does the same), so a log pasted by hand says what it ran on. Nothing
    personal in it, and no word explain_log takes for trouble; win_play only
    reads the `# exited` line at the end."""
    try:
        from nexus.report import sysinfo
        return sysinfo.brief()
    except Exception:                       # noqa: BLE001 — the game starts anyway
        return []


_EXPORT_RE = re.compile(r'^\s*(?:export\s+)?([A-Z_][A-Z0-9_]*)=(.*)$', re.M)


def _logs_command_line(launcher: str) -> bool:
    """This run writes the game's command line into a log
    (launchtiles.logs_command_line: PROTON_LOG, UMU_LOG, WINEDEBUG=+...), set
    in the caller's environment or in the launcher (protongen's debug runs
    put it in the try launcher)."""
    from nexus.launchtiles import logs_command_line
    if logs_command_line(os.environ):
        return True
    try:
        text = Path(launcher).read_text(encoding='utf-8', errors='replace')
    except (OSError, ValueError):
        return False
    found = {}
    for key, value in _EXPORT_RE.findall(text):
        try:
            words = shlex.split(value, comments=True)
        except ValueError:
            words = [value]
        found[key] = words[0] if words else ''
    return logs_command_line(found)


SIGN_IN_READY = "# store sign-in: ready"   # the tracker's line --launch waits for (w-232)


def _store_auth(entry: dict, launcher: str, fh):
    """The store-auth hook (sources.STORE_AUTH): the arguments a store's
    game needs on its own command line, asked for now, just before it
    starts. -> (args, module or None); (None, None) when the game can't
    start (the reason is in the log). Nothing it returns is written."""
    from nexus import sources
    try:
        mod = sources.store_auth(entry)
    except ImportError:
        mod = None
    if mod is None:
        return [], None

    def say(line: str) -> None:
        fh.write(f"# {line}\n")
    try:
        args = mod.launch_args(entry, auth=not _logs_command_line(launcher), say=say)
        fh.write(SIGN_IN_READY + "\n")
        fh.flush()
        return args, mod
    except Exception as e:                  # noqa: BLE001 — the store's own error text is safe
        msg = str(e) if getattr(e, 'kind', None) else "The store's sign-in failed"
        fh.write(f"# {msg}; the game wasn't started\n")
        # Started from a Steam shortcut or the app menu, nobody reads the log.
        try:
            platform.notify_local(f"{entry.get('display_name') or entry.get('slug')} didn't start",
                                  msg + (" in Nexus › Accounts and keys"
                                         if getattr(e, 'kind', None) == 'auth' else ''))
        except OSError:
            pass
        return None, None


@contextlib.contextmanager
def _terminate_as_exit():
    """While inside, SIGTERM ends the tracker through SystemExit, so its
    finally blocks run (a store's token file is removed). Main thread only."""
    import signal
    if threading.current_thread() is not threading.main_thread():
        yield
        return

    def stop(signum, frame):
        raise SystemExit(128 + signum)
    try:
        before = signal.signal(signal.SIGTERM, stop)
    except (ValueError, OSError):
        yield
        return
    try:
        yield
    finally:
        signal.signal(signal.SIGTERM, before)


def _run_session(slug: str, launcher: str, out: Path, started: datetime,
                 notes: list[str] = ()) -> tuple[int, float]:
    """Run launch.sh (Linux) or the game's exe from its own folder (Windows),
    then wait for anything left in the game's prefix or folder. Returns
    (exit code, seconds played)."""
    with open(out, 'w', encoding='utf-8') as fh:
        fh.write(f"# {slug} launched {started.isoformat(timespec='seconds')}\n")
        fh.write(''.join(f"# {line}\n" for line in _system_block()))
        for n in notes:
            fh.write(n + '\n')
        fh.flush()
        packaged = launcher.startswith('shell:AppsFolder\\')
        exe = not launcher.endswith('.sh')
        signed = registry_get(slug) or {}   # what the sign-in was made for; cleaned up with it
        extra, auth = ([], None) if packaged else _store_auth(signed, launcher, fh)
        fh.flush()
        if extra is None:           # the store said no (sign in again): nothing started
            fh.write("\n# exited 1 after 0.0 min\n")
            return 1, 0.0
        with contextlib.ExitStack() as run:
            if auth is not None:
                # Its token file goes once nothing of the game runs any more (a
                # bootstrapper hands over to the real game), whatever ends the
                # run (SIGTERM too).
                run.enter_context(_terminate_as_exit())
                if hasattr(auth, 'launch_done'):
                    run.callback(auth.launch_done, signed)
            if packaged:            # a Store app: Windows starts it, we follow its folder
                rc = 0 if platform.open_url(launcher) else 1
            else:
                rc = _start_game(launcher, exe, fh, extra)
            del extra
            # A launcher stub can start the real game and exit; the session lasts
            # as long as anything still runs in the game's prefix (or folder).
            entry = registry_get(slug) or {}
            grace = (0 if not exe or rc != 0          # a crash hands over nothing
                     else APPX_GRACE if packaged else HANDOVER_GRACE)
            t0 = time.monotonic()
            lingering, quiet_since, last_seen, asked_again = False, t0, t0, False
            while True:
                now = time.monotonic()
                if game_processes(entry):
                    lingering, quiet_since = True, now
                    last_seen = now
                elif now - quiet_since >= grace:
                    break
                elif packaged and not lingering and not asked_again and now - t0 >= APPX_RETRY:
                    # Windows ignores a start while the app is still closing from
                    # the last run: ask once more.
                    asked_again = True
                    platform.open_url(launcher)
                    fh.write(f"# not up after {APPX_RETRY} s; asked Windows again\n")
                time.sleep(5 if lingering or not grace else 1)
        if lingering:
            fh.write("\n# the launcher exited first; waited for the game's processes\n")
        elif grace:                 # Windows: it never came up (a crash: cmd_launch says)
            for line in _defender_notes(entry, started):
                fh.write(f"# {line}\n")
        elapsed = (datetime.now() - started).total_seconds()
        if grace:                   # Windows: play ends when the game was last seen
            elapsed = last_seen - t0 if lingering else 0.0
        fh.write(f"\n# exited {rc} after {elapsed / 60:.1f} min\n")
    return rc, elapsed


# Siblings, imported last: they import this module too, and every use
# below is inside a function, so the cycle resolves at call time.
from .apply import _require_entry, regen_launch_sh  # noqa: E402
from .launchprofile import format_launch_options, try_profile  # noqa: E402
from .runner import resolve_game_proton  # noqa: E402
from .config import load_config  # noqa: E402
from .manage import _cover_path, _game_by_id, _read_shortcuts  # noqa: E402
from .registry import (load_registry, registry_get, registry_lock, save_registry,
    set_registry_steam_appid, touch_last_played, update_registry_entry)  # noqa: E402
from .steam import (_shortcut_uid, _wait_for_steam_closed, _write_compat_mapping,
    load_shortcuts, save_shortcuts, split_game_shortcuts)  # noqa: E402
from .runner import proton_by_name  # noqa: E402
from .launchbase import ensure_launchers_current  # noqa: E402
