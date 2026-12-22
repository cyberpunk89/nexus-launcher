"""Install a game from a store's own servers (w-205 the plan, w-206 the
install; GOG's is the first). The store side is an adapter module with
`resolve(id)` (what an install takes), `fetcher(id, deps=)`, `redist_manifest`,
`setup_steps`, `launch_exe` and `ERROR` (what it raises); the engine is
nexus/depot.py and the programs run through nexus/cli/runner.py. Epic plugs in
by adding its module to ADAPTERS. Internal: the app runs it
(--store-install gog:<id>); --dry-run asks the store for nothing signed and
writes nothing. Linux installs into a prefix (or natively); the Windows
edition into <install base>\\<slug>, its setup programs behind one UAC
prompt (_where says which).

Nothing signed (a download address, a token) is ever printed, logged or put
in the unfinished-install marker; errors name the status only."""

import collections
import contextlib
import importlib
import json
import os
import re
import shlex
import shutil
import sys
import threading
import time
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

from nexus.sources import CONTENT_ADAPTERS as ADAPTERS, launcher_name
from .common import existing_ancestor
from .stores import _fail, _say

_SPEC = re.compile(r'([a-z]+):([A-Za-z0-9_.-]{1,64})')   # gog: digits; epic: an app name


def _parse(spec: str):
    """(store, id) of 'store:id', or None. The id's pattern is the store's:
    GOG's are digits, Epic's an app name."""
    m = _SPEC.fullmatch(spec or '')
    if not m or m.group(1) not in ADAPTERS or (m.group(1) == 'gog' and not m.group(2).isdigit()):
        return None
    return m.group(1), m.group(2)


class _Refusal(Exception):
    def __init__(self, message: str, kind: str = 'input'):
        super().__init__(message)
        self.kind = kind


Where = collections.namedtuple('Where', 'dest support_dir win pfx_needed')


def _where(game_dir: Path, slug: str, store: str, pid: str, prefix: 'bool | None' = None) -> Where:
    """Where a Windows build's files go: `dest` (the game), `support_dir`
    (the store's support files), `win` (a path as the setup programs see
    it) and whether a prefix is made. With Proton (or `prefix`, for an
    entry that has one): inside game_dir/pfx, like any Windows game on
    Linux. The Windows edition: game_dir itself, support files in its
    .nexus folder, no prefix."""
    from nexus import features
    from . import repack
    from .common import win_path
    if prefix is None:
        prefix = features.has('proton')
    if prefix:
        pfx = Path(game_dir) / 'pfx'
        return Where(repack.silent_target(pfx, slug),
                     pfx / 'drive_c' / 'nexus' / f'{store}-support' / pid,
                     lambda path: win_path(path, pfx), True)
    return Where(Path(game_dir), Path(game_dir) / '.nexus' / f'{store}-support' / pid, str, False)


def pick_platform(linux_ver, win_ver, prefer_native: bool, can_native: bool) -> str:
    """Which build of a game to install: 'linux', 'windows' or 'ask'. The
    Linux one when it exists and is preferred; 'ask' only when both versions
    are numbers and Windows is strictly newer. A version that isn't a number
    never makes it ask."""
    if not (can_native and prefer_native):
        return 'windows'
    from nexus.report.relay import version_tuple
    try:
        lin, win = version_tuple(linux_ver or ''), version_tuple(win_ver or '')
    except ValueError:
        return 'linux'
    return 'ask' if lin and win and win > lin else 'linux'


def _edition(inst=None) -> None:
    """Refuse where this build can't manage the game: a native one needs
    native_games, one in a Wine prefix needs Proton (the Windows edition
    manages its own installs, made without a prefix). Without an `inst`
    yet there is nothing to refuse."""
    from nexus import features
    from .registry import is_native
    if inst is None:
        return
    if is_native(inst.entry):
        if not features.has('native_games'):
            raise _Refusal("Native Linux games aren't available here", 'unsupported')
    elif inst.entry.get('wine_prefix') and not features.has('proton'):
        raise _Refusal("That game was installed into a Wine prefix; only the Linux edition "
                       "can manage it", 'unsupported')


def _size(n: int) -> str:
    for unit, step in (('GB', 1e9), ('MB', 1e6), ('KB', 1e3)):
        if n >= step:
            return f"{n / step:.1f} {unit}"
    return f"{n} bytes"


def _resolved(spec: str, base, name: str | None):
    """(store, adapter, Resolved, slug, game_dir) for `spec`; _Refusal when
    it can't be installed. Asks the store for nothing signed."""
    from .common import make_slug
    m = _parse(spec)
    if not m:
        raise _Refusal(f"Not a store game: {spec!r}. Write it like gog:<product id> or epic:<app name>.")
    adapter = importlib.import_module(ADAPTERS[m[0]])
    try:
        r = adapter.resolve(m[1])
    except adapter.ERROR as e:
        raise _Refusal(_clean(str(e)), getattr(e, 'kind', 'network')) from None
    slug = make_slug(name or r.title)
    return m[0], adapter, r, slug, Path(base) / slug


def _decide(spec: str, base, name: str | None, want: str = 'auto') -> SimpleNamespace:
    """Which build of `spec` to install, and what the store has of each:
    store, adapter, pid, title, slug, game_dir, `choice` (what pick_platform
    says; 'ask' when the app should ask), `platform` ('linux' or 'windows':
    what a run installs, a CLI never asks), `inst` and `file` (the Linux
    installer and its one file, or None), `win` (the Windows Resolved, or
    None when GOG has no build we can install). `want` is --platform:
    'auto' follows [gog] prefer_native. _Refusal when it can't be installed."""
    from nexus import features
    from .common import make_slug
    from .config import load_config
    from .repack import read_incomplete_marker
    m = _parse(spec)
    if not m:
        raise _Refusal(f"Not a store game: {spec!r}. Write it like gog:<product id> or epic:<app name>.")
    store, pid = m
    adapter = importlib.import_module(ADAPTERS[store])
    prefer = load_config().get('prefer_native', True)
    can = features.has('native_games') and hasattr(adapter, 'native_installer')
    try:
        title = adapter.owned_title(pid)
    except adapter.ERROR as e:
        raise _Refusal(_clean(str(e)), getattr(e, 'kind', 'network')) from None
    slug = make_slug(name or title)
    marker = read_incomplete_marker(Path(base) / slug)
    if want == 'auto' and marker and marker.get('source') == spec:
        want = marker.get('platform') or 'windows'     # an unfinished install keeps its build
    if want == 'linux' and not can:
        raise _Refusal("Native Linux games aren't available here", 'unsupported')
    inst = file = None
    if can and (want == 'linux' or (want == 'auto' and prefer)):
        try:
            inst = adapter.native_installer(pid)
            file = adapter.one_file(inst) if inst else None
        except adapter.ERROR as e:
            if want == 'linux':
                raise _Refusal(_clean(str(e)), getattr(e, 'kind', 'network')) from None
            inst = file = None             # not asked for by name: carry on with Windows
        if file is None and want == 'linux':
            raise _Refusal("GOG has no Linux installer for that game", 'missing')
    win = None
    if want != 'linux':
        try:
            _, _, win, _, _ = _resolved(spec, base, name)
        except _Refusal:
            if want == 'windows' or file is None:
                raise
    if file is None:
        choice = 'windows'
    elif want != 'auto':
        choice = want
    elif win is None:
        choice = 'linux'
    else:
        choice = pick_platform(inst['version'], win.version, prefer, True)
    return SimpleNamespace(store=store, adapter=adapter, pid=pid, title=title, slug=slug,
                           game_dir=Path(base) / slug, choice=choice,
                           platform='linux' if choice in ('linux', 'ask') else 'windows',
                           inst=inst, file=file, win=win)


MANIFEST = Path('.nexus') / 'store-manifest.json'


def _record(r, store: str, not_run=(), once=()) -> dict:
    """The saved record of resolved build `r` (manifests as they are).
    `deps` leaves out the ones in `not_run` (declined, failed, not fetched),
    so the next update offers them again; `once` adds the keys of the setup
    steps that run once per game (Epic's prerequisite)."""
    return {'v': 1, 'store': store, 'id': r.pid, 'build': r.build, 'version': r.version,
            'lang': r.lang, 'deps': [d['id'] for d in r.dependencies if d['id'] not in not_run]
            + [k for k in once if k not in not_run],
            'game': r.game, 'support': r.support,
            'platform': getattr(r, 'platform', 'windows')}


def _owned(adapter, pid: str, r=None) -> list:
    """The DLC you own for `pid` ([{'id', 'name'}]): the store's own answer
    from what it keeps offline. Best effort: [] when the store has none to
    say or anything goes wrong."""
    try:
        got = adapter.owned_dlc(pid, r) if hasattr(adapter, 'owned_dlc') else []
        return [{'id': str(d['id']), 'name': str(d['name'])} for d in got]
    except Exception:                                   # noqa: BLE001 - a hint, never a failure
        return []


def _owned_of(ctx) -> list:
    """The owned DLC for a `_decide` result: from the Windows build when it
    was read, else (a Linux-only run) from the store's product list alone."""
    stub = ctx.win
    if stub is None and hasattr(ctx.adapter, 'dlc_stub'):
        stub = ctx.adapter.dlc_stub(ctx.pid)
    return _owned(ctx.adapter, ctx.pid, stub)


_ID = re.compile(r'[A-Za-z0-9_.-]{1,64}')


def _dlc_choice(raw) -> 'str | frozenset':
    """--dlc: 'all' (the default), 'none' or the set of DLC ids to install."""
    text = str(raw or 'all').strip()
    if text in ('all', 'none'):
        return text
    ids = [i for i in text.split(',') if i]
    if not ids or not all(_ID.fullmatch(i) for i in ids):
        raise _Refusal("--dlc takes all, none or DLC ids separated by commas", 'input')
    return frozenset(ids)


def _ids_arg(raw, flag: str) -> list:
    """The DLC ids of --add or --remove ('1,2'); [] for none."""
    ids = [i for i in str(raw or '').split(',') if i]
    if not all(_ID.fullmatch(i) for i in ids):
        raise _Refusal(f"{flag} takes DLC ids separated by commas", 'input')
    return ids


def _dlc_rows(adapter, r, pid: str, platform: str = 'windows', lang: str = 'en-US',
              owned: 'list | None' = None) -> list:
    """The owned DLC with what each takes, [{'id', 'name', 'size' (on disk),
    'download', 'need', 'state'}]: 'ok' (can be installed), 'none' (nothing
    to download: an unlock), 'platform' (not in this platform's build) or
    'build' (the store wouldn't say; 'why'). Asks the store only as far as
    its adapter must (GOG's Windows build: not at all). Never raises."""
    owned = _owned(adapter, pid, r) if owned is None else owned
    if not owned:
        return []
    try:
        if platform == 'linux':
            if hasattr(adapter, 'native_dlc_listing'):
                return adapter.native_dlc_listing(owned, lang)
            state = 'platform'
        elif hasattr(adapter, 'dlc_listing') and r is not None:
            return adapter.dlc_listing(r, owned)
        else:
            state = 'none'
        return [{'id': d['id'], 'name': d['name'], 'size': 0, 'download': 0, 'need': 0,
                 'state': state} for d in owned]
    except Exception as e:                              # noqa: BLE001 - the plan still stands
        why = _clean(e)
        return [{'id': d['id'], 'name': d['name'], 'size': 0, 'download': 0, 'need': 0,
                 'state': 'build', 'why': why} for d in owned]


def _chosen(rows: list, choice) -> list:
    """The rows `choice` installs: the ones that can be."""
    return [d for d in rows if d['state'] == 'ok'
            and (choice == 'all' or (choice != 'none' and d['id'] in choice))]


def _left_out(rows: list, installed) -> list:
    """The owned DLC that could be installed and isn't ([{'id', 'name'}]):
    what the game page reminds of."""
    have = {str(i) for i in installed}
    return [{'id': d['id'], 'name': d['name']} for d in rows
            if d['state'] == 'ok' and d['id'] not in have]


def _dlc_fetch(adapter, r, want: list, dest, support_dir) -> tuple:
    """(content, failed, need) for the DLC rows `want` of build `r`:
    {id: DlcContent} with their lists fetched, [{'id', 'name', 'reason'}]
    for the ones that wouldn't be, and the room the rest take on top of the
    game. Never raises on one DLC: the game still installs."""
    from nexus import depot
    if not want or not hasattr(adapter, 'dlc_content'):
        return {}, [], 0
    owned = [{'id': d['id'], 'name': d['name']} for d in want]
    try:
        content, why = adapter.dlc_content(r, [d['id'] for d in want], owned=owned)
    except adapter.ERROR as e:
        content, why = {}, {d['id']: _clean(e) for d in want}
    names = {d['id']: d['name'] for d in want}
    failed = [{'id': i, 'name': names[i], 'reason': _clean(t)} for i, t in why.items()]
    need = 0
    for i in list(content):
        d = content[i]
        try:
            need += depot.plan(d.game, dest).need + depot.plan(d.support, support_dir).need
        except depot.DepotError:
            failed.append({'id': i, 'name': d.name, 'reason': "its file list can't be installed safely"})
            del content[i]
    return content, failed, need


def _say_dlc(dlc: list, installed=(), failed=()) -> None:
    from .common import log
    if installed:
        log.print(f"  DLC installed: {_names([{'name': d.name} for d in installed])}.")
    for f in failed:
        log.print(f"  [!] {f['name']} wasn't installed: {f['reason']}")
    if dlc:
        log.print(f"  Owned DLC not installed: {_names(dlc)}. Add it from the game's Manage page.")


def _dlc_refresh(adapter, r, saved: list) -> dict:
    """{id: DlcContent} for the DLC installed (`saved` records) that build
    `r` still has: their lists as the store gives them now. A DLC the build
    dropped, or one the store wouldn't answer for, is left out (it keeps
    what it has). Never raises: an update of the game goes on."""
    if not saved or not hasattr(adapter, 'dlc_content'):
        return {}
    try:
        got, _ = adapter.dlc_content(r, [d['id'] for d in saved],
                                     owned=[{'id': d['id'], 'name': d['name']} for d in saved])
        return got
    except adapter.ERROR:
        return {}


def _dlc_fields(done, failed, left_out) -> dict:
    """The registry fields that say which DLC a game has (the game page
    reads them): `store_dlc` installed, `store_dlc_failed`, `store_dlc_left_out`;
    each only while it has something to say (update_registry_entry drops None)."""
    got = {'store_dlc': [{'id': d.id, 'name': d.name} for d in done],
           'store_dlc_failed': list(failed), 'store_dlc_left_out': list(left_out)}
    return {k: v for k, v in got.items() if v}


DLC_KEYS = ('store_dlc', 'store_dlc_failed', 'store_dlc_left_out')


def _names(dlc: list, cap: int = 5) -> str:
    names = [d['name'] for d in dlc]
    return ', '.join(names[:cap]) + (f" and {len(names) - cap} more" if len(names) > cap else '')


def _dlc_saved(d) -> dict:
    """One installed DLC (a DlcContent) as it is kept beside the game."""
    from nexus import depot
    return {'id': d.id, 'name': d.name, 'ref': d.ref, 'version': d.version, 'extra': d.extra,
            'game': depot.dump(d.game), 'support': depot.dump(d.support)}


def _save_manifest(game_dir, r, store: str = 'gog', not_run=(), once=(), dlc=(), parts=(),
                   failed=()) -> None:
    """What was installed, kept next to the game (it moves, rolls back and
    goes with it): verify and update work from this, not from the store.
    `dlc`: the owned DLC the install left out (kept for the game page);
    `parts`: the DLC installed (DlcContent, or the records `_load_manifest`
    gives back), each with its own file lists; `failed`: the ones that
    didn't install."""
    from nexus import depot, net
    rec = _record(r, store, not_run, once)
    data = {**rec, 'game': depot.dump(r.game), 'support': depot.dump(r.support),
            **({'dlc_left_out': list(dlc)} if dlc else {}),
            **({'dlc_installed': [_dlc_saved(_part(d)) for d in parts]} if parts else {}),
            **({'dlc_failed': list(failed)} if failed else {})}
    try:
        net.write_atomic(Path(game_dir) / MANIFEST, json.dumps(data))
    except OSError:
        pass                      # only verify/update lose the shortcut: they resolve again


def _load_manifest(game_dir) -> 'dict | None':
    """The saved record with its manifests loaded, or None (missing, torn,
    or from some other version of this file)."""
    from nexus import depot
    try:
        data = json.loads((Path(game_dir) / MANIFEST).read_text(encoding='utf-8'))
        if data.get('v') != 1:
            return None
        out = {**data, 'game': depot.load(data['game']), 'support': depot.load(data['support'])}
    except (OSError, ValueError, KeyError, AttributeError, depot.DepotError):
        return None
    out['dlc_installed'], out['dlc_unreadable'] = [], []
    for d in data.get('dlc_installed') or ():
        try:
            out['dlc_installed'].append({**d, 'game': depot.load(d['game']),
                                         'support': depot.load(d['support'])})
        except (KeyError, TypeError, AttributeError, depot.DepotError):
            # one DLC's list is gone: the game's still checks, and the DLC is kept
            # as failed (`_unreadable`) instead of silently dropped
            if isinstance(d, dict) and d.get('id'):
                out['dlc_unreadable'].append({'id': str(d['id']), 'name': str(d.get('name') or d['id']),
                                              'reason': "its saved file list couldn't be read"})
    return out


def _unreadable(saved: dict, failed=()) -> list:
    """`failed` plus the DLC whose saved list couldn't be read (they stay listed as failed)."""
    have = {f.get('id') for f in failed if isinstance(f, dict)}
    return [*failed, *(f for f in (saved or {}).get('dlc_unreadable') or () if f['id'] not in have)]


def _shadows(layers) -> dict:
    """`layers`: [(key, depot.Manifest, folder)] in the order they were written.
    {key: the paths (case-blind) a later layer of the same folder also lists}:
    what an update of that layer must neither overwrite nor delete, the later
    writer having won them."""
    out, later = {}, {}
    for key, m, folder in reversed(list(layers)):
        seen = later.setdefault(str(folder), set())
        out[key] = set(seen)
        seen |= {e.path.casefold() for e in m.entries}
    return out


def _hide(m, paths):
    """`m` without the entries at `paths` (case-blind); itself when none."""
    if not paths or m is None:
        return m
    return m.only([e for e in m.entries if e.path.casefold() not in paths])


def _without_later(layers) -> list:
    """`layers`: [(depot.Manifest, folder)] in the order they were written (the
    game, then each DLC). Each manifest without the paths (case-blind) a later
    layer of the same folder also lists: the later writer won, so a check
    expects its version, never the earlier one's."""
    out, later = [], {}
    for m, folder in reversed(list(layers)):
        seen = later.setdefault(str(folder), set())
        out.append(m.only([e for e in m.entries if e.path.casefold() not in seen]))
        seen |= {e.path.casefold() for e in m.entries}
    return out[::-1]


def _part(d):
    """A saved DLC record (as `_load_manifest` gives it) as the DlcContent
    the engine works with; a DlcContent as it is."""
    from nexus.sources import DlcContent
    if isinstance(d, dict):
        return DlcContent(d['id'], d['name'], d['game'], d['support'], None, d.get('ref') or d['id'],
                          d.get('version') or '', d.get('extra') or {})
    return d


Installed = collections.namedtuple('Installed', 'slug entry store pid adapter game_dir dest support_dir')


def _lock_path(game_dir: Path) -> Path:
    """The lock file an install, update or verify of the game folder holds:
    one per folder (case-blind on Windows), in Nexus's cache rather than the
    games folder, which an uninstall leaves empty."""
    import hashlib
    from nexus import paths
    key = os.path.normcase(os.path.abspath(game_dir)).encode('utf-8', 'surrogateescape')
    return paths.CACHE_DIR / 'locks' / f"{hashlib.sha1(key).hexdigest()[:20]}.lock"


def _hold(held: contextlib.ExitStack, game_dir: Path, name: str, entry=None) -> None:
    """One install, update or verify of a game at a time (the CLI and the
    GUI could both start one), held until `held` closes. With `entry`: not
    while the game runs either (uninstall's check; the GUI's too)."""
    from nexus import platform
    lock = _lock_path(game_dir)
    try:
        lock.parent.mkdir(parents=True, exist_ok=True)
        held.enter_context(platform.file_lock(lock, blocking=False))
    except BlockingIOError:
        raise _Refusal(f"{name} is already being installed or updated; "
                       f"wait for that to finish", 'busy') from None
    except OSError:
        pass                                # an unwritable folder fails later, with its own words
    if entry is not None:
        from .sunshine import game_processes
        if game_processes(entry):
            raise _Refusal(f"{name} is running. Quit it and try again", 'running')


def _installed(spec: str) -> Installed:
    """The installed store game `spec` (gog:<id>) is: its registry entry and
    where its files are (from the registry's prefix, so a moved game is
    found). _Refusal when it isn't a store install of ours."""
    from .registry import is_native, load_registry
    m = _parse(spec)
    if not m:
        raise _Refusal(f"Not a store game: {spec!r}. Write it like gog:<product id> or epic:<app name>.")
    store, pid = m
    for slug, entry in load_registry()['games'].items():
        if entry.get('store') == store and str(entry.get('store_id')) == pid:
            if entry.get('adopted'):            # another launcher's copy (cli/adopt.py)
                raise _Refusal(f"{launcher_name(entry['adopted'])} keeps this copy: update "
                               f"or verify it there", 'managed')
            if is_native(entry) and entry.get('install_dir'):      # no prefix: its own folder
                root = Path(entry['install_dir'])
                return Installed(slug, entry, store, pid, importlib.import_module(ADAPTERS[store]),
                                 root.parent, root, None)
            adapter = importlib.import_module(ADAPTERS[store])
            if entry.get('wine_prefix'):
                game_dir = Path(entry['wine_prefix']).parent
                at = _where(game_dir, slug, store, pid, prefix=True)
            elif entry.get('platform') == 'windows' and entry.get('install_dir'):
                game_dir = Path(entry['install_dir'])       # the Windows edition's own folder
                at = _where(game_dir, slug, store, pid, prefix=False)
            else:
                break
            return Installed(slug, entry, store, pid, adapter, game_dir, at.dest, at.support_dir)
    raise _Refusal(f"{spec} isn't installed from {store} here", 'missing')


def _plan(spec: str, base, name: str | None = None, want: str = 'auto', dlc='all') -> dict:
    from nexus import depot
    from .common import existing_ancestor
    ctx = _decide(spec, base, name, want)
    dest = ctx.game_dir
    try:
        free = shutil.disk_usage(existing_ancestor(dest)).free
    except OSError:
        free = None
    platforms = []
    if ctx.inst:
        platforms.append({'platform': 'linux', 'version': ctx.inst['version']})
    if ctx.win:
        platforms.append({'platform': 'windows', 'version': ctx.win.version})
    rows = _dlc_rows(ctx.adapter, ctx.win, ctx.pid,
                     'linux' if ctx.choice == 'linux' else 'windows',
                     ctx.win.lang if ctx.win else 'en-US', owned=_owned_of(ctx))
    picked = _chosen(rows, _dlc_choice(dlc))
    # `dlc`: every owned DLC and what it takes (the install sheet's rows);
    # `dlc_install`: the ids --dlc picks; `dlc_left_out`: the ones that could
    # be installed and aren't.
    extra = {'platforms': platforms, 'choice': ctx.choice, 'dlc': rows,
             'dlc_install': [d['id'] for d in picked],
             'dlc_left_out': _left_out(rows, [d['id'] for d in picked])}
    if ctx.choice == 'linux':                       # what GOG says; the unpacked size is a guess
        total = ctx.file['size']
        need = 2 * total
        return {'store': ctx.store, 'id': ctx.pid, 'title': ctx.title,
                'build': ctx.inst['version'], 'version': ctx.inst['version'], 'lang': 'en-US',
                'dest': str(dest), 'files': 0, 'download': total, 'size': total, 'need': need,
                'free': free, 'short_by': max(0, need - free) if free is not None else 0,
                'support_files': 0, 'script': False, 'dependencies': [], **extra}
    r = ctx.win
    try:
        plan = depot.plan(r.game, dest)               # a plan only: creates nothing
    except depot.DepotError:
        raise _Refusal("The store's file list for that game can't be installed safely",
                       'manifest') from None
    return {'store': ctx.store, 'id': r.pid, 'title': r.title, 'build': r.build,
            'version': r.version, 'lang': r.lang, 'dest': str(dest), 'files': plan.files_total,
            'download': plan.download, 'size': r.size, 'need': plan.need, 'free': free,
            'short_by': plan.short_by(free) if free is not None else 0,
            'support_files': sum(e.kind == 'file' for e in r.support.entries),
            'script': r.script,
            'dependencies': [{'id': d['id'], 'name': d['name'], 'size': d['size']}
                             for d in r.dependencies], **extra}


def _clean(text: str) -> str:
    """`text` with anything that looks like an address gone: whatever an
    error carried, it is never printed."""
    return re.sub(r'\S*://\S*|\?\S*', 'an address', str(text))


def _text(p: dict) -> str:
    native = p.get('choice') == 'linux'
    lines = [f"{p['title']} ({p['store']}:{p['id']}), build {p['build']}, version {p['version']}, "
             f"{p['lang']}" + (" (Linux version)" if native else ""),
             f"Install to {p['dest']}",
             (f"Installer: download {_size(p['download'])}, about {_size(p['size'])} on disk"
              if native else
              f"{p['files']} files: download {_size(p['download'])}, "
              f"{_size(p['size'])} on disk")]
    if p.get('choice') == 'ask':
        lines.append("Also has a Linux version: "
                     + ", ".join(f"{q['platform']} {q['version']}" for q in p['platforms']))
    if p['free'] is not None:
        lines.append(f"Free space {_size(p['free'])}" + (f", short by {_size(p['short_by'])}"
                                                         if p['short_by'] else ""))
    have = set(p.get('dlc_install') or ())
    if have:
        lines.append("DLC installed with it: " + _names([d for d in p.get('dlc') or ()
                                                        if d['id'] in have]))
    if p.get('dlc_left_out'):
        lines.append("Owned DLC not installed: " + _names(p['dlc_left_out']))
    if p['dependencies']:
        lines.append("Dependencies: " + ", ".join(d['id'] for d in p['dependencies']))
    if p['support_files']:
        lines.append(f"{p['support_files']} support files")
    if p['script']:
        lines.append("Has an install script")
    return '\n'.join(lines)


def cmd_store_install(args, base) -> None:
    """--store-install STORE:ID: a dry run prints the plan; otherwise the game
    is installed (Linux: into a prefix of its own, like any Windows game)."""
    as_json = args.json
    try:
        if args.dry_run:
            plan = _plan(args.store_install, base, args.name, getattr(args, 'platform', 'auto'),
                         getattr(args, 'dlc', 'all'))
            _say(as_json, plan, _text(plan))
        else:
            _install(args, base)
    except _Refusal as e:
        _fail(as_json, e)


class _Ticker:
    """`progress` events (bytes written of bytes expected) for verify and
    repair: the GUI's job shows them; at most four a second."""

    def __init__(self, expected: int):
        from .common import emit_event
        self.emit, self.expected, self.base, self.at = emit_event, expected, 0, 0.0

    def __call__(self, p) -> None:
        now = time.monotonic()
        if now - self.at < 0.25 and p.written < p.expected:
            return
        self.at = now
        self.emit('progress', {'written': min(self.base + p.written, self.expected),
                               'expected': self.expected})


def _saved_or_resolved(inst: Installed) -> dict:
    """The record of the installed build: the file kept beside the game, else
    the store's list for that build (kept from now on). _Refusal when the
    store can't say or no longer has that build."""
    saved = _load_manifest(inst.game_dir)
    if saved:
        return saved
    entry = inst.entry
    try:
        r = inst.adapter.resolve(inst.pid, lang=entry.get('store_lang') or 'en-US',
                                 build_id=entry.get('store_build') or '0')
    except inst.adapter.ERROR as e:
        kind = getattr(e, 'kind', 'network')
        if kind in ('unsupported', 'missing'):
            raise _Refusal("The store no longer lists the build you have; "
                           "update to the newest, then verify", 'gone') from None
        raise _Refusal(_clean(str(e)), kind) from None
    # The prerequisite may have run for this build already: keep its key.
    once = [st['once'] for st in inst.adapter.setup_steps(r, game_win='', support_win='', lang=r.lang)
            if st.get('once')] if hasattr(inst.adapter, 'setup_steps') else []
    _save_manifest(inst.game_dir, r, inst.store, once=once)
    return _record(r, inst.store, once=once)


def cmd_store_update(args, base) -> None:
    """--store-update STORE:ID: bring an installed store game to the store's
    newest build, fetching only the chunks that changed."""
    as_json = args.json
    try:
        with contextlib.ExitStack() as held:
            _update(args, base, held)
    except _Refusal as e:
        _fail(as_json, e)


def _update(args, base, held: contextlib.ExitStack) -> None:
    from nexus import depot, net, paths
    from . import repack, runner
    from .config import load_config
    from .common import emit_event, existing_ancestor, log, LOG_DIR, Logger, use_logger
    from .registry import is_native, update_registry_entry
    from .repack import InstallReport
    from .snapshots import auto_snapshot
    _edition()
    spec = args.store_update
    inst = _installed(spec)
    _edition(inst)
    _hold(held, inst.game_dir, inst.entry.get('display_name') or inst.slug, inst.entry)
    if is_native(inst.entry):
        return _update_native(args, base, inst)
    adapter, store, slug, entry = inst.adapter, inst.store, inst.slug, inst.entry
    saved = _saved_or_resolved(inst)
    name = entry.get('display_name') or slug
    try:
        r = adapter.resolve(inst.pid, lang=saved['lang'])
    except adapter.ERROR as e:
        raise _Refusal(_clean(e), getattr(e, 'kind', 'network')) from None
    dlc_saved = saved.get('dlc_installed') or []
    dlc_new = _dlc_refresh(adapter, r, dlc_saved)
    dlc_changed = [d for d in dlc_saved if d['id'] in dlc_new
                   and dlc_new[d['id']].game.build != d['game'].build]
    if r.build == saved['build'] and not dlc_changed:
        if entry.get('store_build') != r.build or entry.get('store_updating'):
            update_registry_entry(slug, store_build=r.build, store_version=r.version,
                                  store_updating=None)
        _say(args.json, {'updated': False, 'build': r.build, 'version': r.version},
             f"{name} is up to date (version {r.version}).")
        return
    old = (saved['game'], saved['support'])
    cache = paths.CACHE_DIR / store / 'redist'
    old_dlc = {d['id']: d for d in dlc_saved}
    # the layers as they will be (a changed DLC's new list, else what is saved), in the order
    # written: a path a later layer ships is left alone by the earlier layer's update
    layers = [('game', r.game, inst.dest), ('support', r.support, inst.support_dir)]
    for d in dlc_saved:
        now = dlc_new.get(d['id'])
        layers += [(f"{d['id']}:game", now.game if now else d['game'], inst.dest),
                   (f"{d['id']}:support", now.support if now else d['support'], inst.support_dir)]
    shadow = _shadows(layers)
    try:
        game_plan = depot.plan(_hide(r.game, shadow['game']), inst.dest,
                               old=_hide(old[0], shadow['game']))
        support_plan = depot.plan(_hide(r.support, shadow['support']), inst.support_dir,
                                  old=_hide(old[1], shadow['support']))
        dlc_need = sum(depot.plan(_hide(d.game, shadow.get(f'{d.id}:game')), inst.dest,
                                  old=_hide((old_dlc.get(d.id) or {}).get('game'),
                                            shadow.get(f'{d.id}:game'))).need
                       + depot.plan(_hide(d.support, shadow.get(f'{d.id}:support')), inst.support_dir,
                                    old=_hide((old_dlc.get(d.id) or {}).get('support'),
                                              shadow.get(f'{d.id}:support'))).need
                       for d in dlc_new.values())
    except depot.DepotError:
        raise _Refusal("The store's file list for that game can't be installed safely",
                       'manifest') from None
    at = _where(inst.game_dir, slug, store, inst.pid, prefix=bool(entry.get('wine_prefix')))
    likely = (runner.select_runner(load_config().get('runner', 'auto'), runner.find_proton())
              if at.pfx_needed else None)
    need = game_plan.need + support_plan.need + dlc_need + sum(
        d['size'] for d in r.dependencies
        if d['exe'] and d['id'] not in saved['deps'] and not _ships(d, likely)
        and not _cached(cache, d).is_dir())
    fetch_errors = (depot.DepotError, adapter.ERROR, net.NetError, OSError)
    with InstallReport(f'store-{store}-{inst.pid}') as report:
        report.slug = slug
        report.data['update'] = True
        if not args.skip_disk_check:
            try:
                free = shutil.disk_usage(existing_ancestor(inst.game_dir)).free
            except OSError:
                free = None
            if free is not None and need > free:
                log.print(f"  [!] The update needs {_size(need)}; {_size(free)} is free.")
                repack.refuse_low_disk(report)
        try:
            fetch = adapter.fetcher(inst.pid)
        except adapter.ERROR as e:
            raise _Refusal(_clean(e), getattr(e, 'kind', 'network')) from None
        report.begin()
        if args.log or args.debug:
            use_logger(Logger(LOG_DIR / f"{slug}-{datetime.now():%Y%m%d-%H%M%S}.log"))
        log.section(f"Updating {name} from {store}")
        log.print(f"  Build:       {saved['build']} ({saved['version']}) to {r.build} ({r.version})")
        log.print(f"  Folder:      {inst.game_dir}")
        _warn_long_paths(name, ((r.game, inst.dest), (r.support, inst.support_dir)))
        if entry.get('store_updating') != r.build:
            auto_snapshot(slug, 'update', Path(entry.get('install_base') or base))
        else:
            log.print("  Resuming an unfinished update.")
        update_registry_entry(slug, store_updating=r.build)     # a kill leaves it pending
        repack._install_session(slug, name, inst.game_dir)
        pfx = None
        if at.pfx_needed:
            log.print("\n[1/5] Finding the prefix...")
            pfx = runner.prepare_prefix(inst.game_dir, debug=args.debug)
            if not (pfx.path / 'drive_c').is_dir():
                log.print("  [!] The prefix isn't there; nothing was downloaded.")
                sys.exit(1)
            log.print(f"  Runner:      {pfx.label}")
        else:
            log.print("\n[1/5] Getting the folder ready...")
        ctx = SimpleNamespace(adapter=adapter, store=store, report=report, pfx=pfx, name=name,
                              dest=inst.dest, support_dir=inst.support_dir, win=at.win,
                              game_dir=inst.game_dir, marker=None, fetch=fetch,
                              fetch_errors=fetch_errors, cache=cache,
                              hint="Run the update again from the library to carry on.",
                              dlc=list(dlc_new.values()), old_dlc=old_dlc, shadow=shadow)
        skipped = _fetch_and_setup(ctx, r, old=old, deps_done=set(saved['deps']))
        if skipped:
            _say_skipped(skipped)
        done = {d.id: d for d in ctx.dlc_done}          # a DLC that didn't update keeps what it has
        parts = [done.get(d['id']) or _part(d) for d in dlc_saved]
        failed = _unreadable(saved, [f for f in entry.get('store_dlc_failed') or ()
                                     if isinstance(f, dict) and f.get('id') not in {d.id for d in parts}])
        dlc = _left_out(_dlc_rows(adapter, r, r.pid, 'windows', r.lang), [d.id for d in parts])
        _say_dlc(dlc, ctx.dlc_done)
        _save_manifest(inst.game_dir, r, store, ctx.not_run,
                       [*(k for k in saved['deps'] if k.startswith('prereq:')), *ctx.once], dlc,
                       parts, failed)
        before = entry.get('store_skipped') or []
        still = [n for n in before if n not in ctx.ran] + [n for n in skipped if n not in before]
        fields = {'store_build': r.build, 'store_version': r.version, 'store_lang': r.lang,
                  'store_updating': None, 'store_skipped': still or None,
                  **dict.fromkeys(DLC_KEYS), **_dlc_fields(parts, failed, dlc)}
        if hasattr(adapter, 'registry_extra'):          # what the launch needs of this build
            fields.update(adapter.registry_extra(r))
        exe = entry.get('exe')
        found = adapter.launch_exe(r, inst.dest) if hasattr(adapter, 'launch_exe') else None
        moved = found is not None and str(found) != exe and not (exe and Path(exe).is_file())
        if moved:                   # the store renamed the program; a program picked by hand stays
            fields['exe'] = exe = str(found)
        update_registry_entry(slug, **fields)
        if moved:
            _rewrite_launcher(slug)
        report.stage('finish', "Finishing")
        if exe and not Path(exe).is_file():
            log.print(f"  [!] {Path(exe).name} isn't in this version; "
                      f"check the game's launch program in its settings.")
        report.installed(slug)
        emit_event('installed', {'slug': slug, 'name': name, 'source': spec, 'update': True, 'version': r.version,
                                 'repack_trashed': False, 'steam_pending': False,
                                 'skipped': skipped, 'dlc_left_out': dlc,
                                 'dlc': [d.name for d in ctx.dlc_done]})
        log.section("Done!")
        log.print(f"  {name} is now version {r.version}.")
        log.close()


def _rewrite_launcher(slug: str) -> None:
    """launch.sh again from the registry entry (its program changed)."""
    from .apply import regen_launch_sh
    from .config import load_config
    from .registry import registry_get
    from .runner import resolve_game_proton
    from .common import log
    entry = registry_get(slug)
    if entry:
        config = load_config()
        try:
            regen_launch_sh(entry, config, resolve_game_proton(entry, config, quiet=True))
        except Exception as e:          # best effort: the update itself is done
            log.print(f"  [!] launch.sh wasn't rewritten ({type(e).__name__}); "
                      f"it still names the old program.")


def cmd_store_verify(args, base) -> None:
    """--store-verify STORE:ID: read every file of an installed store game,
    fetch again only the ones that are missing or wrong."""
    as_json = args.json
    try:
        _verify(args.store_verify, base, as_json)
    except _Refusal as e:
        _fail(as_json, e)


def _verify(spec: str, base, as_json: bool) -> None:
    with contextlib.ExitStack() as held:
        _verify_held(spec, base, as_json, held)


def _verify_held(spec: str, base, as_json: bool, held: contextlib.ExitStack) -> None:
    from nexus import depot, net
    from .registry import is_native
    _edition()
    inst = _installed(spec)
    _edition(inst)
    _hold(held, inst.game_dir, inst.entry.get('display_name') or inst.slug, inst.entry)
    if inst.entry.get('store_updating'):
        raise _Refusal("Finish the update first", 'busy')
    if is_native(inst.entry):
        return _verify_native(inst, as_json)
    saved = _saved_or_resolved(inst)
    # the game's files, then each installed DLC's (its record says how to fetch it again)
    jobs = [(saved['game'], inst.dest, None), (saved['support'], inst.support_dir, None)]
    for d in saved.get('dlc_installed') or ():
        jobs += [(d['game'], inst.dest, d), (d['support'], inst.support_dir, d)]
    # a path the base and a DLC both ship is the later one's: check it once, against that
    jobs = [(m, folder, who) for m, (_, folder, who)
            in zip(_without_later([(m, f) for m, f, _ in jobs]), jobs)]
    ticker = _Ticker(sum(e.size for m, _, _ in jobs for e in m.entries))
    checked, broken = 0, []
    try:
        for m, folder, who in jobs:
            found = depot.verify(folder, m, progress=ticker)
            checked += sum(e.kind == 'file' for e in m.entries)
            broken.append((m, folder, found, who))
            ticker.base += sum(e.size for e in m.entries)
    except depot.DepotError as e:
        raise _Refusal(_clean(e), getattr(e, 'kind', 'manifest')) from None
    count = sum(len(found) for _, _, found, _ in broken)
    repaired = 0
    if count:
        try:
            fetches = {}
            for m, folder, found, who in broken:
                if found:
                    key = who['id'] if who else None
                    if key not in fetches:
                        fetches[key] = (inst.adapter.dlc_fetcher(who) if who
                                        else inst.adapter.fetcher(inst.pid))
                    plan = depot.plan(m.only(found), folder)
                    ticker.base, ticker.expected = 0, max(plan.write, 1)
                    depot.run(plan, fetches[key], progress=ticker)
                    repaired += len(found)
        except (depot.DepotError, inst.adapter.ERROR, net.NetError, OSError) as e:
            kind = getattr(e, 'kind', 'network')
            gone = kind in ('missing', 'gone')      # the store dropped what it needs
            raise _Refusal(f"{count - repaired} of {count} damaged files weren't fixed: "
                           f"{_clean(e)}" + ("; update to the newest, then verify"
                                             if gone and 'update' not in str(e) else ''),
                           'gone' if gone else kind) from None
    names = ', '.join(e.path for _, _, found, _ in broken for e in found[:5])
    _say(as_json, {'checked': checked, 'broken': count, 'repaired': repaired},
         (f"Checked {checked} files: all fine." if not count else
          f"Checked {checked} files; fixed {repaired} {'that was' if repaired == 1 else 'that were'} damaged or missing ({names}"
          f"{', ...' if count > 5 else ''})."))


def _verify_native(inst: Installed, as_json: bool) -> None:
    """--store-verify of a native game: the saved file list against the
    folder (nothing is fetched when it matches), the installed DLC's too;
    damaged or missing files come out of their installer again, which is
    fetched only then, and only when the store still has the version that is
    installed."""
    from nexus import depot, net
    saved = _load_manifest(inst.game_dir)
    if not saved:
        raise _Refusal("Nexus has no file list for this game; update it to make one", 'gone')
    adapter = inst.adapter
    # (the installer's product, its saved file list, the version, the DLC record or None)
    parts = [(inst.pid, saved['game'], saved['version'], None)] + [
        (d['id'], d['game'], d.get('version') or '', d) for d in saved['dlc_installed']]
    parts = [(pid, m, v, who) for m, (pid, _, v, who)
             in zip(_without_later([(m, inst.dest) for _, m, _, _ in parts]), parts)]
    ticker = _Ticker(sum(e.size for _, m, _, _ in parts for e in m.entries))
    checked, bad = 0, []
    try:
        for pid, m, version, who in parts:
            found = depot.verify(inst.dest, m, progress=ticker, posix=True)
            checked += sum(e.kind == 'file' for e in m.entries)
            ticker.base += sum(e.size for e in m.entries)
            bad.append((pid, version, found))
    except depot.DepotError as e:
        raise _Refusal(_clean(e), getattr(e, 'kind', 'manifest')) from None
    total, repaired = sum(len(found) for _, _, found in bad), 0
    if total:
        try:
            for pid, version, found in bad:
                if not found:
                    continue
                latest = adapter.native_installer(pid, saved['lang'] if pid == inst.pid else 'en-US')
                if not latest or latest['version'] != version:
                    raise _Refusal("The store has moved on from the version you have; "
                                   "update to the newest, then verify", 'gone')
                file = adapter.one_file(latest)
                need = sum(e.size for e in found if e.kind == 'file')
                try:
                    free = shutil.disk_usage(existing_ancestor(inst.game_dir)).free
                except OSError:
                    free = None
                if free is not None and max(need, file['size']) > free:   # the whole installer comes first
                    raise _Refusal(f"Not enough free space to fetch the installer "
                                   f"({_size(max(need, file['size']))} needed)", 'disk')
                _unpack_native(SimpleNamespace(skip_disk_check=False), None, adapter, pid,
                               file, version, inst.game_dir, inst.dest,
                               inst.entry.get('display_name') or inst.slug,
                               only={e.path for e in found}, need=need)
                repaired += len(found)
        except (depot.DepotError, adapter.ERROR, net.NetError, OSError) as e:
            raise _Refusal(f"{total - repaired} of {total} damaged files weren't fixed: "
                           f"{_clean(e)}", getattr(e, 'kind', 'network')) from None
    names = ', '.join(e.path for _, _, found in bad for e in found[:5])
    _say(as_json, {'checked': checked, 'broken': total, 'repaired': repaired},
         (f"Checked {checked} files: all fine." if not total else
          f"Checked {checked} files; fixed {repaired} {'that was' if repaired == 1 else 'that were'} damaged or missing ({names}"
          f"{', ...' if total > 5 else ''})."))


def _update_native(args, base, inst: Installed) -> None:
    """--store-update of a native game: the store's newest installer is
    fetched whole and unpacked over the folder (a snapshot first on btrfs);
    files the new version no longer has are removed by the saved list."""
    from nexus import depot, net
    from . import repack
    from .common import emit_event, log, LOG_DIR, Logger, use_logger
    from .registry import update_registry_entry
    from .repack import InstallReport
    from .snapshots import auto_snapshot
    adapter, store, slug, entry = inst.adapter, inst.store, inst.slug, inst.entry
    name = entry.get('display_name') or slug
    spec = args.store_update
    saved = _load_manifest(inst.game_dir)
    try:
        latest = adapter.native_installer(inst.pid, (saved or {}).get('lang') or 'en-US')
        file = adapter.one_file(latest) if latest else None
    except adapter.ERROR as e:
        raise _Refusal(_clean(e), getattr(e, 'kind', 'network')) from None
    if not latest:
        raise _Refusal("The store no longer has a Linux version of that game", 'missing')
    version = latest['version']
    dlc_saved = (saved or {}).get('dlc_installed') or []
    stale = []                                   # installed DLC whose installer has a newer version
    for d in dlc_saved:
        try:
            got = adapter.native_installer(d['id'], 'en-US')
        except adapter.ERROR:
            continue
        if got and got['version'] != (d.get('version') or ''):
            stale.append(d)
    base_new = not (version == entry.get('store_build') and not entry.get('store_updating'))
    if not base_new and not stale:
        _say(args.json, {'updated': False, 'build': version, 'version': version},
             f"{name} is up to date (version {version}).")
        return
    fetch_errors = (depot.DepotError, adapter.ERROR, net.NetError, OSError)
    with InstallReport(f'store-{store}-{inst.pid}') as report:
        report.slug = slug
        report.data['update'] = True
        if not args.skip_disk_check:
            try:
                free = shutil.disk_usage(existing_ancestor(inst.game_dir)).free
            except OSError:
                free = None
            if free is not None and file['size'] > free and base_new:
                log.print(f"  [!] The update needs {_size(file['size'])}; {_size(free)} is free.")
                repack.refuse_low_disk(report)
        report.begin()
        if args.log or args.debug:
            use_logger(Logger(LOG_DIR / f"{slug}-{datetime.now():%Y%m%d-%H%M%S}.log"))
        log.section(f"Updating {name} from {store}")
        log.print(f"  Version:     {entry.get('store_version') or '?'} to {version} (Linux)")
        log.print(f"  Folder:      {inst.game_dir}")
        if entry.get('store_updating') != version:
            auto_snapshot(slug, 'update', Path(entry.get('install_base') or base))
        else:
            log.print("  Resuming an unfinished update.")
        update_registry_entry(slug, store_updating=version)     # a kill leaves it pending
        repack._install_session(slug, name, inst.game_dir)
        report.update(source=store, title=name)
        try:
            if base_new:
                files = _unpack_native(args, report, adapter, inst.pid, file, version,
                                       inst.game_dir, inst.dest, name)
                if saved:                                       # what the new version dropped
                    mine = {e.path.casefold() for d in dlc_saved for e in d['game'].entries}
                    gone = [e for e in depot.diff(saved['game'], files).removed
                            if e.path.casefold() not in mine]   # a DLC that is installed keeps its own
                    if gone:
                        depot.remove(inst.dest, saved['game'].only(gone), posix=True)
            else:
                files = saved['game']
        except fetch_errors as e:
            _fatal(report, e, "The update stopped", "Run the update again from the library "
                                                    "to carry on.")
        # The DLC in the order they were installed: a newer one comes out of its installer
        # whole; the others only where the base just wrote a file they also ship, so that
        # file keeps the DLC's version (the later writer wins).
        written = {e.path.casefold() for e in files.entries if e.kind == 'file'} if base_new \
            else set()
        got = {}
        stale_ids = {d['id'] for d in stale}
        for d in dlc_saved:
            ours = {e.path.casefold() for e in d['game'].entries if e.kind == 'file'}
            if d['id'] in stale_ids:
                keep = {e.path.casefold() for e in files.entries} | {
                    e.path.casefold() for o in dlc_saved if o is not d for e in o['game'].entries}
                new, _ = _native_dlc(args, report, adapter, [{'id': d['id'], 'name': d['name']}],
                                     inst.game_dir, inst.dest, old={d['id']: d}, keep=keep)
                for c in new:               # a DLC that didn't update keeps what it has
                    got[c.id] = c
                    written |= {e.path.casefold() for e in c.game.entries if e.kind == 'file'}
            elif ours & written:
                _reapply_dlc(args, report, adapter, d, ours & written, inst)
        parts = [got.get(d['id']) or _part(d) for d in dlc_saved]
        failed = _unreadable(saved or {}, entry.get('store_dlc_failed') or ())
        left = entry.get('store_dlc_left_out') or ()
        _save_manifest(inst.game_dir, _native_record(inst.pid, version, files), store,
                       dlc=left, parts=parts, failed=failed)
        update_registry_entry(slug, store_build=version, store_version=version,
                              store_lang='en-US', store_updating=None,
                              **{**dict.fromkeys(DLC_KEYS),
                                 **_dlc_fields([_part(d) for d in parts], failed, left)})
        report.stage('finish', "Finishing")
        exe = entry.get('exe')
        if exe and not Path(exe).is_file():
            log.print(f"  [!] {Path(exe).name} isn't in this version; "
                      f"check the game's launch program in its settings.")
        report.installed(slug)
        emit_event('installed', {'slug': slug, 'name': name, 'source': spec, 'update': True,
                                 'version': version, 'repack_trashed': False,
                                 'steam_pending': False})
        log.section("Done!")
        log.print(f"  {name} is now version {version}.")
        log.close()


def _reapply_dlc(args, report, adapter, rec: dict, paths: set, inst: Installed) -> None:
    """After the base was unpacked again: the files of installed DLC `rec` that
    the base also ships (`paths`, case-blind) come out of the DLC's installer
    again, so they keep the DLC's version. Said, not fatal, when it can't."""
    from nexus import depot, net
    from .common import log
    try:
        got = adapter.native_installer(rec['id'], 'en-US')
        if not got or got['version'] != (rec.get('version') or ''):
            raise _Refusal("the store has moved on from the version you have", 'gone')
        _unpack_native(args, report, adapter, rec['id'], adapter.one_file(got), got['version'],
                       inst.game_dir, inst.dest, rec['name'],
                       only={e.path for e in rec['game'].entries if e.path.casefold() in paths})
    except (depot.DepotError, adapter.ERROR, net.NetError, OSError, _Refusal) as e:
        log.print(f"  [!] Couldn't put {rec['name']}'s files back over the new version: "
                  f"{_clean(e)}. Verify and repair the game to fix them.")


class _Meter:
    """Progress of one depot.run, as the `download` event and the progress
    file, at most twice a second (it is called from the download threads)."""

    WINDOW_S = 5.0              # the download rate is the average over this long

    def __init__(self, report):
        from .common import emit_event
        self.report, self.emit, self.at, self.last = report, emit_event, 0.0, None
        self.lock = threading.Lock()
        self.samples = collections.deque()      # (when, bytes downloaded) of the ticks

    def _rate(self, now: float, done: int) -> float | None:
        """Bytes a second over the last WINDOW_S of ticks; None at the first."""
        if self.samples and done < self.samples[-1][1]:
            self.samples.clear()                # a new depot.run counts from 0 again
        self.samples.append((now, done))
        while len(self.samples) > 2 and now - self.samples[1][0] >= self.WINDOW_S:
            self.samples.popleft()
        (t0, d0), (t1, d1) = self.samples[0], self.samples[-1]
        return round((d1 - d0) / (t1 - t0), 1) if t1 > t0 else None

    def __call__(self, p) -> None:
        with self.lock:
            now = time.monotonic()
            if now - self.at < 0.5 and p.downloaded < p.download_total:
                return
            if (p.downloaded, p.download_total) == self.last:
                return
            self.at, self.last = now, (p.downloaded, p.download_total)
            rate = self._rate(now, p.downloaded)
            self.emit('download', {'done': p.downloaded, 'total': p.download_total})
        self.report.update(downloaded=p.downloaded, download_total=p.download_total,
                           files_done=p.files_done, files_total=p.files_total,
                           download_rate=rate)


def _find(plan, rel: str):
    """Where `rel` (as a manifest spells it) is on disk: its own path, else
    the one file of that name, whatever its case or folder."""
    low = rel.replace('\\', '/').casefold()
    for path, real in plan.paths.items():
        if path.casefold() == low:
            return real
    same = [real for path, real in plan.paths.items()
            if path.casefold().rsplit('/', 1)[-1] == low.rsplit('/', 1)[-1]]
    return same[0] if len(same) == 1 else None


def _fatal(report, e, what: str, hint: str = "Resume it from the library, or discard it there.") -> None:
    """The install stops here; what is done stays for the resume."""
    from .common import log
    from nexus import depot
    kind = getattr(e, 'kind', 'network')
    log.print(f"\n  [!] {what}: {_clean(e)}")
    log.print(f"      {hint}")
    report.failed('disk' if kind == 'disk' else 'error')
    sys.exit(1)


def _cached(cache: Path, dep) -> Path:
    return cache / f"{re.sub(r'[^A-Za-z0-9_.-]', '_', dep['id'])}-{dep['manifest'][:12]}"


def _ships(dep, kind) -> bool:
    """Proton brings this redistributable (the script interpreter always runs)."""
    from .repack import proton_ships
    return (kind in ('umu', 'proton') and not dep['in_game']
            and proton_ships(Path(dep['exe'].replace('\\', '/')).name))


def _fetch_and_setup(ctx, r, old=None, deps_done=()) -> None:
    """Steps 2-4 of an install or an update: fetch the game's files (with
    `old` = (game, support) manifests of the build now on disk, only what
    changed), the support files and the redistributables, then run setup.
    `ctx` carries the report, the prefix (None on Windows), the paths, how
    the setup programs see a path (`win`) and the fetcher; a
    redistributable in `deps_done` was run for an earlier build and is
    left out; a ctx with a marker keeps what ran in it. -> the names of the
    setup programs that didn't run because the admin prompt was declined.
    Fills ctx.not_run (dependency ids that didn't run or fail: left out of
    the saved deps), ctx.ran (names of the programs that ran) and ctx.once
    (keys of the run-once setup steps, saved with the deps)."""
    from nexus import depot, platform, torrent
    from . import repack, runner
    from .common import log
    adapter, store, report, pfx, name = ctx.adapter, ctx.store, ctx.report, ctx.pfx, ctx.name
    dest, support_dir, game_dir, marker = ctx.dest, ctx.support_dir, ctx.game_dir, ctx.marker
    fetch, fetch_errors, cache = ctx.fetch, ctx.fetch_errors, ctx.cache
    ctx.not_run, ctx.ran, ctx.once = set(), set(), []
    ctx.dlc_done, ctx.dlc_failed = [], []
    old_dlc = getattr(ctx, 'old_dlc', None) or {}
    shadow = getattr(ctx, 'shadow', None) or {}
    game_plan = depot.plan(_hide(r.game, shadow.get('game')), dest,
                           old=_hide(old[0], shadow.get('game')) if old else None)
    support_plan = depot.plan(_hide(r.support, shadow.get('support')), support_dir,
                              old=_hide(old[1], shadow.get('support')) if old else None)

    meter = _Meter(report)
    report.update(source=store, title=name)
    report.stage('download', "Downloading the game")
    log.print(f"\n[2/5] Downloading {name} ({_size(game_plan.download)})...")
    try:
        depot.run(game_plan, fetch, progress=meter)
    except fetch_errors as e:
        _fatal(report, e, "The download stopped", ctx.hint)
    log.print("  Done.")

    log.print("\n[3/5] Downloading what setup needs...")
    try:
        depot.run(support_plan, fetch, progress=meter)
    except fetch_errors as e:
        _fatal(report, e, "The download stopped", ctx.hint)
    for d in getattr(ctx, 'dlc', ()):                  # DLC: one that fails never stops the game
        prev = old_dlc.get(d.id)
        try:
            plan_g = depot.plan(_hide(d.game, shadow.get(f'{d.id}:game')), dest,
                                old=_hide(prev['game'], shadow.get(f'{d.id}:game')) if prev else None)
            plan_s = depot.plan(_hide(d.support, shadow.get(f'{d.id}:support')), support_dir,
                                old=_hide(prev['support'], shadow.get(f'{d.id}:support')) if prev else None)
            log.print(f"  {d.name} (DLC, {_size(plan_g.download + plan_s.download)})...")
            depot.run(plan_g, d.fetch, progress=meter)
            depot.run(plan_s, d.fetch, progress=meter)
            ctx.dlc_done.append(d)
        except fetch_errors as e:
            ctx.dlc_failed.append({'id': d.id, 'name': d.name, 'reason': _clean(e)})
            log.print(f"  [!] {d.name} wasn't fetched: {_clean(e)}")
    tools, dep_plans, dep_fetch = [], {}, None
    others = [k for k, p in torrent.load_progress().items()     # running, not ended
              if k.startswith('store-') and k != f'store-{store}-{r.pid}'
              and not p.get('end')]
    for dep in r.dependencies:
        if not dep['exe'] or (dep['id'] in deps_done and not dep['in_game']):
            continue                                   # none, or run for an earlier build
        if _ships(dep, pfx.runner if pfx else None):
            log.print(f"  {dep['name']}: Proton brings it, skipped.")
            continue
        try:
            m = adapter.redist_manifest(dep)
            folder = _cached(cache, dep)
            cache.mkdir(parents=True, exist_ok=True)
            with platform.file_lock(folder.with_name(folder.name + '.lock')):
                plan = depot.plan(m, folder, old=m)    # what another install fetched counts
                if plan.pending:
                    dep_fetch = dep_fetch or adapter.fetcher(deps=True)
                    log.print(f"  {dep['name']} ({_size(plan.download)})...")
                    depot.run(plan, dep_fetch, progress=meter)
            if not others:                             # nobody else may be using an old one
                stem = re.escape(folder.name.rsplit('-', 1)[0])
                for stale in cache.iterdir():
                    if stale != folder and re.fullmatch(stem + '-[0-9a-f]{12}', stale.name):
                        shutil.rmtree(stale, ignore_errors=True)
        except fetch_errors as e:
            log.print(f"  [!] {dep['name']} wasn't fetched: {_clean(e)}")
            ctx.not_run.add(dep['id'])
            continue
        dep_plans[dep['id']] = plan
        if not dep['in_game']:
            exe = _find(plan, dep['exe'])
            if exe is not None:
                args_ = [a.strip('"') for a in shlex.split(dep['args'], posix=False)]
                tools.append(runner.Tool(dep['name'], exe, args_, key=dep['id']))

    log.print("\n[4/5] Running setup...")
    report.stage('install', "Installing")
    base_steps = [] if getattr(ctx, 'dlc_only', False) else adapter.setup_steps(
        r, game_win=ctx.win(dest), support_win=ctx.win(support_dir), lang=r.lang)
    for step in base_steps:
        once = step.get('once')
        if once and once in deps_done:
            continue                                   # run for an earlier build
        plan = dep_plans.get(step['dep']) if step['dep'] else game_plan
        exe = _find(plan, step['exe']) if plan else None
        if exe is None:
            log.print(f"  [!] {step['name']} wasn't found; skipping it.")
            continue
        if once:
            ctx.once.append(once)
        tools.append(runner.Tool(step['name'], exe, step['args'], key=once or step['name']))
    if hasattr(adapter, 'dlc_setup_steps'):
        for d in ctx.dlc_done:
            for step in adapter.dlc_setup_steps(r, d, game_win=ctx.win(dest),
                                                support_win=ctx.win(support_dir), lang=r.lang):
                plan = dep_plans.get(step['dep'])
                exe = _find(plan, step['exe']) if plan else None
                if exe is not None:
                    tools.append(runner.Tool(step['name'], exe, step['args'], key=step['name']))
    done = set(marker.get('done') or ()) if marker else set()
    tools = [t for t in tools if (t.key or t.name) not in done]

    ok = runner.WINDOWS_OK if pfx is None else {0}

    def finished(key, rc):
        if rc is None:
            return                                     # not run: the admin prompt was declined
        if rc not in ok:
            log.print(f"  [!] {key} exited {rc}; the game may still run.")
            return
        done.add(key)                                  # kept now: a kill can't redo it
        if marker is not None:
            marker['done'] = sorted(done)
            repack.write_incomplete_marker(game_dir, marker)
    if not tools:
        return []
    got = runner.run_windows_tools(tools, pfx, on_done=finished)
    for t in tools:
        rc = got.get(t.key or t.name, 0)
        if rc is None or rc not in ok:
            ctx.not_run.add(t.key or t.name)
        if rc is not None:
            ctx.ran.add(t.name)
    return [t.name for t in tools if got.get(t.key or t.name, 0) is None]


def _warn_long_paths(name: str, jobs) -> None:
    """Say so when a file of (manifest, folder) `jobs` would pass Windows'
    260 characters while long paths are off (as Windows ships): the depot
    writes it anyway (platform.long_path), but the game, its setup or
    Explorer may not reach it."""
    from nexus import platform
    from .common import log
    if platform.long_paths_enabled():
        return
    longest = max((len(str(folder)) + 1 + len(e.path) for m, folder in jobs for e in m.entries),
                  default=0)
    if longest >= 260:                     # MAX_PATH counts the closing NUL
        log.print(f"  [!] Windows' long paths are off and {name}'s deepest file would be "
                  f"{longest} characters long: past 260, the game may fail to find it. "
                  f"A shorter install folder avoids it.")


def _say_skipped(names: list) -> None:
    from .common import log
    log.print(f"  [!] Redistributables skipped (the admin prompt was declined): "
              f"{', '.join(names)}. The game may still run without them.")


def _claim(args, report, spec: str, name: str, slug: str, game_dir: Path, need: int):
    """The checks every install starts with, before any folder is made: not
    already installed, the folder free (or an unfinished install of this
    game), and room for `need` bytes. -> the unfinished install's marker, or
    None."""
    from nexus import depot
    from . import repack
    from .common import existing_ancestor, log
    from .registry import registry_get
    marker = repack.read_incomplete_marker(game_dir)
    if registry_get(slug):
        raise _Refusal(f"'{slug}' is already installed ({game_dir})", 'exists')
    if marker is None and game_dir.is_dir() and not any(game_dir.iterdir()):
        game_dir.rmdir()                  # made, then killed before its marker
    if game_dir.exists() and (marker is None or marker.get('source') != spec):
        raise _Refusal(f"{game_dir} is already there and isn't an unfinished install "
                       f"of {name}", 'exists')
    if not args.skip_disk_check:
        try:
            free = shutil.disk_usage(existing_ancestor(game_dir)).free
        except OSError:
            free = None
        if free is not None and need > free:
            log.print(f"  [!] {name} needs {_size(need)}; {_size(free)} is free.")
            repack.refuse_low_disk(report)
    return marker


def _new_marker(game_dir: Path, name: str, spec: str, platform: str, custom: str | None,
                dlc: str = 'all', **extra) -> dict:
    """The unfinished-install marker of a store install; its argv resumes the
    same build (`platform` is settled, so a resume never asks) with the same
    DLC. `custom` is the name the user gave, if any."""
    from . import repack
    marker = {'name': name, 'source': spec, 'platform': platform, 'done': [],
              'argv': ['--store-install', spec, '--yes', '--platform', platform,
                       *(['--name', custom] if custom else []),
                       *(['--dlc', dlc] if dlc != 'all' else [])],
              'started': datetime.now().isoformat(timespec='seconds'), **extra}
    repack.write_incomplete_marker(game_dir, marker)
    return marker


def _install(args, base) -> None:
    _edition()                             # the Windows edition: refused before any request
    ctx = _decide(args.store_install, base, args.name, getattr(args, 'platform', 'auto'))
    with contextlib.ExitStack() as held:
        _hold(held, ctx.game_dir, args.name or ctx.title)
        if ctx.platform == 'linux':
            _install_native(args, base, ctx)
        else:
            _install_windows(args, base, ctx)


def _installer_path(game_dir: Path, file_id: str, version: str) -> Path:
    """Where a native game's installer is kept while it installs: next to the
    game (the right drive for the disk check), named by file and version (a
    store reuses a file id for every version), gone once it is unpacked."""
    tag = re.sub(r'[^A-Za-z0-9_.-]', '_', f"{file_id}-{version}")
    return game_dir / '.nexus' / f"installer-{tag}.sh"


def _unpack_native(args, report, adapter, pid: str, file: dict, version: str, game_dir: Path,
                   install_dir: Path, name: str, *, only=None, need: int | None = None):
    """The part every native run shares: download the installer (a cut
    download resumes from its part file), check the room for what it
    unpacks to, unpack it into `install_dir` (`only`: just those paths), and
    delete it. -> the depot.Manifest of the files written. Errors are
    raised as they are (a refusal for disk goes through the report when
    there is one); the caller says what stopped."""
    from nexus import archive, depot, net
    from . import repack
    from .common import existing_ancestor, log
    installer = _installer_path(game_dir, file['id'], version)
    say = log.print if report else (lambda *a: None)     # a verify keeps stdout for its JSON
    say(f"\n[1/3] Downloading {name} ({_size(file['size'])})...")
    if report:
        report.stage('download', "Downloading the game")
    if installer.is_file():
        say("  The installer is already here.")
    else:
        meter = _Meter(report) if report else None

        def progress(done: int, total: int) -> None:
            if meter:
                meter(SimpleNamespace(downloaded=done, download_total=total or file['size'],
                                      files_done=0, files_total=1))
        adapter.download_installer(pid, file['id'], installer, progress)
    say("  Done.")
    say("\n[2/3] Unpacking...")
    if report:
        report.stage('install', "Unpacking the game")
    def bad_installer(e):
        if e.kind in ('manifest', 'hash'):               # a bad installer is never reused
            installer.unlink(missing_ok=True)
            net.part_path(installer).unlink(missing_ok=True)
    try:
        total = archive.measure(installer) if need is None else need
    except depot.DepotError as e:
        bad_installer(e)
        raise
    if not args.skip_disk_check:
        try:
            free = shutil.disk_usage(existing_ancestor(game_dir)).free
        except OSError:
            free = None
        if free is not None and total > free:            # the installer stays: it resumes
            say(f"  [!] {name} needs {_size(total)} unpacked; {_size(free)} is free.")
            if report:
                repack.refuse_low_disk(report)
            raise _Refusal(f"Not enough free space ({_size(total)} needed)", 'disk')
    ticker = _Ticker(max(total, 1))
    try:
        files = archive.extract_zip(
            installer, install_dir, build=version, only=only,
            progress=lambda done, size: ticker(SimpleNamespace(written=done, expected=size)))
    except depot.DepotError as e:
        bad_installer(e)
        raise
    installer.unlink(missing_ok=True)
    net.part_path(installer).unlink(missing_ok=True)
    return files


def _native_dlc(args, report, adapter, rows: list, game_dir, install_dir, old=None,
                keep=()) -> tuple:
    """Each DLC row's own Linux installer, unpacked over the game's folder
    (`old`: {id: its saved record}, for the files an update drops, except the
    paths (case-blind) in `keep`, which something else still lists).
    -> ([DlcContent installed], [{'id', 'name', 'reason'}]). One that fails
    never stops the others or the game."""
    from nexus import depot, net
    from nexus.sources import DlcContent
    from .common import log
    parts, failed = [], []
    for d in rows:
        try:
            got = adapter.native_installer(d['id'], 'en-US')
            file = adapter.one_file(got) if got else None
            if file is None:
                raise _Refusal("GOG has no Linux installer for it", 'missing')
            files = _unpack_native(args, report, adapter, d['id'], file, got['version'], game_dir,
                                   install_dir, d['name'])
            prev = (old or {}).get(d['id'])
            if prev:                                        # what the new version dropped
                gone = [e for e in depot.diff(prev['game'], files).removed
                        if e.path.casefold() not in keep]
                if gone:
                    depot.remove(install_dir, prev['game'].only(gone), posix=True)
            parts.append(DlcContent(d['id'], d['name'], files, depot.Manifest(got['version'], ()),
                                    None, d['id'], got['version']))
        except (depot.DepotError, adapter.ERROR, net.NetError, OSError, _Refusal) as e:
            failed.append({'id': d['id'], 'name': d['name'], 'reason': _clean(e)})
            log.print(f"  [!] {d['name']} wasn't installed: {_clean(e)}")
    return parts, failed


def _install_native(args, base, ctx) -> None:
    """A game's Linux build: download GOG's installer (a script with an archive
    behind it), unpack it with nexus/archive.py into <folder>/game, delete it,
    and register the game with its start.sh as the program. No prefix, no
    Wine, no Proton."""
    from nexus import depot, net
    from . import repack
    from .common import emit_event, log, LOG_DIR, Logger, use_logger
    from .snapshots import make_game_dir
    from .repack import InstallReport
    spec = args.store_install
    store, adapter, slug, game_dir = ctx.store, ctx.adapter, ctx.slug, ctx.game_dir
    inst, file = ctx.inst, ctx.file
    version = inst['version']
    name = args.name or ctx.title
    install_dir = game_dir / 'game'
    fetch_errors = (depot.DepotError, adapter.ERROR, net.NetError, OSError)
    choice = _dlc_choice(getattr(args, 'dlc', 'all'))
    rows = _dlc_rows(adapter, ctx.win, ctx.pid, 'linux', 'en-US', owned=_owned_of(ctx))
    wanted = _chosen(rows, choice)
    with InstallReport(f'store-{store}-{ctx.pid}') as report:
        report.slug = slug
        marker = _claim(args, report, spec, name, slug, game_dir,
                        file['size'] + sum(d['download'] for d in wanted))
        report.begin()
        if args.log or args.debug:
            use_logger(Logger(LOG_DIR / f"{slug}-{datetime.now():%Y%m%d-%H%M%S}.log"))
        log.section(f"Installing {name} from {store}")
        log.print(f"  Version:     {version} (Linux)")
        log.print(f"  Folder:      {game_dir}")
        if marker is None:
            if make_game_dir(game_dir):
                log.print("  Filesystem: a btrfs subvolume (snapshots can undo updates)")
            marker = _new_marker(game_dir, name, spec, 'linux', args.name,
                                 getattr(args, 'dlc', 'all'), version=version)
        else:
            log.print("  Resuming an unfinished install.")
            if marker.get('version') != version:            # another version: start over
                for old in (game_dir / '.nexus').glob('*installer-*'):
                    old.unlink(missing_ok=True)
                marker['version'] = version
                repack.write_incomplete_marker(game_dir, marker)
        repack._install_session(slug, name, game_dir)
        report.update(source=store, title=name)
        try:
            files = _unpack_native(args, report, adapter, ctx.pid, file, version, game_dir,
                                   install_dir, name)
        except fetch_errors as e:
            _fatal(report, e, "The install stopped")
        parts, dlc_failed = _native_dlc(args, report, adapter, wanted, game_dir, install_dir)
        dlc = _left_out(rows, [d.id for d in parts])
        _say_dlc(dlc, parts, [])
        _save_manifest(game_dir, _native_record(ctx.pid, version, files), store, dlc=dlc,
                       parts=parts, failed=dlc_failed)

        log.print("\n[3/3] Looking for the game's program...")
        report.stage('finish', "Adding to your launchers")
        start = install_dir / 'start.sh'
        if not start.is_file():
            log.print("  [!] The installer has no start.sh; the install didn't finish.")
            log.print(f"      Discard it with: nexus-cli --discard-incomplete {slug}")
            report.failed('error')
            sys.exit(1)
        if not os.access(start, os.X_OK):
            start.chmod(0o755)
        from .install import _finish_install
        finished = _finish_install(
            args, slug=slug, display_name=name, game_dir=game_dir, wine_prefix=None,
            game_exe=start, install_base=Path(base), runner='native', proton=None,
            extra={'local': True, 'store': store, 'store_id': ctx.pid,
                   'store_build': version, 'store_version': version,
                   'store_lang': 'en-US', 'store_platform': 'linux', 'platform': 'linux',
                   'install_dir': str(install_dir), **_dlc_fields(parts, dlc_failed, dlc)})
        report.installed(slug)
        emit_event('installed', {'slug': slug, 'name': name, 'source': spec,
                                 'repack_trashed': False, 'dlc_left_out': dlc,
                                 'dlc_failed': dlc_failed, 'dlc': [d.name for d in parts],
                                 'steam_pending': finished['steam_pending']})
        log.section("Done!")
        log.print(f"  {name} is in your library. Launch script: {finished['launch']}")
        log.close()


def _native_record(pid: str, version: str, files):
    """What _save_manifest keeps of a native install: its files, no support
    files, no dependencies, 'linux'."""
    from nexus import depot
    return SimpleNamespace(pid=pid, build=version, version=version, lang='en-US',
                           dependencies=[], game=files, platform='linux',
                           support=depot.Manifest(version, (), {}))


def _install_windows(args, base, ctx) -> None:
    """A game's Windows build. Linux: into a prefix of its own, run by
    Proton. The Windows edition: straight into <base>\\<slug>, its
    redistributables and install script run as administrator behind one
    UAC prompt (a declined prompt still leaves the game installed)."""
    from nexus import depot, net, paths
    from . import repack, runner
    from .config import load_config
    from .common import emit_event, existing_ancestor, log, LOG_DIR, Logger, use_logger
    from .snapshots import make_game_dir
    from .repack import InstallReport
    spec = args.store_install
    store, adapter, r, slug, game_dir = ctx.store, ctx.adapter, ctx.win, ctx.slug, ctx.game_dir
    name = args.name or r.title
    at = _where(game_dir, slug, store, r.pid)
    if not at.pfx_needed:                       # Windows folders ignore case
        from .install_win import _case_free_slug
        slug = _case_free_slug(slug, Path(base))
        game_dir = Path(base) / slug
        at = _where(game_dir, slug, store, r.pid)
    dest, support_dir = at.dest, at.support_dir
    cache = paths.CACHE_DIR / store / 'redist'

    try:
        game_plan = depot.plan(r.game, dest)
        support_plan = depot.plan(r.support, support_dir)
    except depot.DepotError:
        raise _Refusal("The store's file list for that game can't be installed safely",
                       'manifest') from None
    likely = (runner.select_runner(load_config().get('runner', 'auto'), runner.find_proton())
              if at.pfx_needed else None)
    choice = _dlc_choice(getattr(args, 'dlc', 'all'))
    rows = _dlc_rows(adapter, r, r.pid, 'windows', r.lang)
    dlc_parts, dlc_failed, dlc_need = _dlc_fetch(adapter, r, _chosen(rows, choice), dest,
                                                 support_dir)

    need = game_plan.need + support_plan.need + dlc_need + sum(
        d['size'] for d in r.dependencies
        if d['exe'] and not _ships(d, likely) and not _cached(cache, d).is_dir())
    fetch_errors = (depot.DepotError, adapter.ERROR, net.NetError, OSError)
    with InstallReport(f'store-{store}-{r.pid}') as report:
        report.slug = slug
        marker = _claim(args, report, spec, name, slug, game_dir, need)
        try:
            fetch = adapter.fetcher(r.pid)              # a game you don't own fails here
        except adapter.ERROR as e:
            raise _Refusal(_clean(e), getattr(e, 'kind', 'network')) from None
        report.begin()
        if args.log or args.debug:
            use_logger(Logger(LOG_DIR / f"{slug}-{datetime.now():%Y%m%d-%H%M%S}.log"))
        log.section(f"Installing {name} from {store}")
        log.print(f"  Build:       {r.build} ({r.version}), {r.lang}")
        log.print(f"  Folder:      {game_dir}")
        _warn_long_paths(name, ((r.game, dest), (r.support, support_dir)))
        if marker is None:
            if make_game_dir(game_dir):
                log.print("  Filesystem: a btrfs subvolume (snapshots can undo updates)")
            marker = _new_marker(game_dir, name, spec, 'windows', args.name,
                                 getattr(args, 'dlc', 'all'))
        else:
            log.print("  Resuming an unfinished install.")
        repack._install_session(slug, name, game_dir)

        pfx = None
        if at.pfx_needed:
            log.print("\n[1/5] Setting up the prefix...")
            pfx = runner.prepare_prefix(game_dir, debug=args.debug)
            if not (pfx.path / 'drive_c').is_dir():
                log.print("  [!] The prefix wasn't made; nothing was downloaded.")
                sys.exit(1)
            log.print(f"  Runner:      {pfx.label}")
            if hasattr(adapter, 'prefix_keys'):          # registry keys the store's games want
                runner.add_prefix_keys(pfx, adapter.prefix_keys(r))
        else:
            log.print("\n[1/5] Getting the folder ready...")
            log.print("  Setup programs run as administrator: Windows asks once.")
        ctx = SimpleNamespace(adapter=adapter, store=store, report=report, pfx=pfx, name=name,
                              dest=dest, support_dir=support_dir, game_dir=game_dir, win=at.win,
                              marker=marker, fetch=fetch, fetch_errors=fetch_errors, cache=cache,
                              hint="Resume it from the library, or discard it there.",
                              dlc=list(dlc_parts.values()))
        skipped = _fetch_and_setup(ctx, r)
        if skipped:
            _say_skipped(skipped)

        dlc = _left_out(rows, [d.id for d in ctx.dlc_done])
        _say_dlc(dlc, ctx.dlc_done, dlc_failed)             # those the fetch left out; the rest said so
        dlc_failed = [*dlc_failed, *ctx.dlc_failed]
        _save_manifest(game_dir, r, store, ctx.not_run, ctx.once, dlc, ctx.dlc_done, dlc_failed)
        log.print("\n[5/5] Looking for the game's program...")
        report.stage('finish', "Adding to your launchers")
        game_exe = adapter.launch_exe(r, dest)
        if game_exe is None:
            cands = [c for c in repack.exe_candidates(dest)      # not the store's own programs
                     if '.nexus' not in c[1].relative_to(dest).parts]
            if not cands and pfx is not None:
                cands = repack.exe_candidates(pfx.path / 'drive_c')
            if cands:
                game_exe = cands[0][1]
                emit_event('exe-candidates', {'slug': slug, 'chosen': str(game_exe),
                                              'candidates': [{'path': str(p), 'size': n}
                                                             for n, p in cands[:3]]})
        if game_exe is None:
            log.print("  [!] No game program found; the install didn't finish.")
            log.print(f"      Discard it with: nexus-cli --discard-incomplete {slug}")
            report.failed('error')
            sys.exit(1)
        log.print(f"  Found: {game_exe.relative_to(pfx.path if pfx else game_dir)}")
        extra = {'local': True, 'store': store, 'store_id': r.pid, 'store_build': r.build,
                 'store_version': r.version, 'store_lang': r.lang, 'store_platform': 'windows',
                 **({'store_skipped': skipped} if skipped else {}),
                 **_dlc_fields(ctx.dlc_done, dlc_failed, dlc),
                 **(adapter.registry_extra(r) if hasattr(adapter, 'registry_extra') else {})}
        if pfx is not None:
            from .install import _finish_install
            finished = _finish_install(
                args, slug=slug, display_name=name, game_dir=game_dir, wine_prefix=pfx.path,
                game_exe=game_exe, install_base=Path(base), runner=pfx.runner,
                proton=pfx.proton, extra=extra)
        else:
            from .install_win import _finish_install_win
            finished = _finish_install_win(
                args, slug=slug, display_name=name, game_dir=game_dir, game_exe=game_exe,
                install_base=Path(base), extra=extra)
        report.installed(slug)
        emit_event('installed', {'slug': slug, 'name': name, 'source': spec,
                                 'repack_trashed': False, 'skipped': skipped,
                                 'dlc_left_out': dlc, 'dlc_failed': dlc_failed,
                                 'dlc': [d.name for d in ctx.dlc_done],
                                 'steam_pending': finished['steam_pending']})
        log.section("Done!")
        if finished.get('launch'):
            log.print(f"  {name} is in your library. Launch script: {finished['launch']}")
        else:
            log.print(f"  {name} is in your library.  Play: nexus-cli --launch {slug}")
        log.close()


# ---- DLC of an installed game (w-249): --store-dlc SPEC --list | --add IDS | --remove IDS ----

def _dlc_size(rec) -> int:
    """The bytes a saved DLC record's files take (its own file list, so
    offline)."""
    return sum(e.size for m in (rec['game'], rec['support']) for e in m.entries if e.kind == 'file')


def _dlc_online(inst: Installed, saved: dict) -> list:
    """The owned DLC of an installed game with what each takes now: rows as
    `_dlc_rows` makes them, for the installed build (the one the game has,
    not the newest). `_Refusal` when the store can't be asked."""
    entry, adapter = inst.entry, inst.adapter
    from .registry import is_native
    if is_native(entry):
        owned = _owned(adapter, inst.pid, adapter.dlc_stub(inst.pid) if hasattr(adapter, 'dlc_stub')
                       else None)
        try:
            return _dlc_rows(adapter, None, inst.pid, 'linux', 'en-US', owned=owned)
        except adapter.ERROR as e:
            raise _Refusal(_clean(e), getattr(e, 'kind', 'network')) from None
    try:
        r = adapter.resolve(inst.pid, lang=entry.get('store_lang') or 'en-US',
                            build_id=entry.get('store_build') or '0')
    except adapter.ERROR as e:
        kind = getattr(e, 'kind', 'network')
        if kind in ('unsupported', 'missing'):
            raise _Refusal("The store no longer lists the build you have; update the game "
                           "first", 'gone') from None
        raise _Refusal(_clean(e), kind) from None
    return _dlc_rows(adapter, r, inst.pid, 'windows', r.lang), r


def cmd_store_dlc(args, base) -> None:
    """--store-dlc STORE:ID: the DLC of an installed store game. Alone (or
    --list) it says which are installed; --add and --remove change them, as
    one job (add what is wanted, remove what is not)."""
    as_json = args.json
    try:
        add, remove = (_ids_arg(getattr(args, k, None), f) for k, f in
                       (('add_dlc', '--add'), ('remove_dlc', '--remove')))
        if set(add) & set(remove):
            raise _Refusal("The same DLC can't be added and removed at once", 'input')
        if add or remove:
            with contextlib.ExitStack() as held:
                _dlc_change(args, base, held, add, remove)
        else:
            _dlc_list(args.store_dlc, as_json)
    except _Refusal as e:
        _fail(as_json, e)


def _dlc_list(spec: str, as_json: bool) -> None:
    """Every DLC the game has a say about, installed or not: [{'id', 'name',
    'installed', 'size', 'download', 'state', 'failed', 'why'}]. What is
    installed comes from the files kept beside the game (offline); the rest
    from the store, and `checked` says whether it answered (`error` why not)."""
    _edition()
    inst = _installed(spec)
    _edition(inst)
    saved = _load_manifest(inst.game_dir) or {}
    have = {d['id']: d for d in saved.get('dlc_installed') or ()}
    for d in inst.entry.get('store_dlc') or ():          # a registry without the file list
        if isinstance(d, dict) and d.get('id') and str(d['id']) not in have:
            have[str(d['id'])] = {'id': str(d['id']), 'name': str(d.get('name') or d['id']),
                                  'game': None, 'support': None}
    failed = {f.get('id'): f for f in inst.entry.get('store_dlc_failed') or () if isinstance(f, dict)}
    rows, error, checked = {}, None, False
    try:
        got = _dlc_online(inst, saved)
        got = got[0] if isinstance(got, tuple) else got
        rows, checked = {d['id']: d for d in got}, True
    except _Refusal as e:
        error = {'kind': e.kind, 'message': str(e)}
    for d in inst.entry.get('store_dlc_left_out') or ():  # what the last look said is still missing
        if isinstance(d, dict) and d.get('id') and not checked:
            rows.setdefault(str(d['id']), {'id': str(d['id']), 'name': str(d.get('name') or d['id']),
                                           'size': 0, 'download': 0, 'need': 0, 'state': 'ok'})
    out = []
    for i in dict.fromkeys([*have, *rows]):
        row, rec = rows.get(i), have.get(i)
        size = _dlc_size(rec) if rec and rec.get('game') else (row or {}).get('size', 0)
        state = (row or {}).get('state') or ('ok' if rec and not checked else 'build')
        out.append({'id': i, 'name': (rec or row)['name'], 'installed': rec is not None,
                    'size': size, 'download': (row or {}).get('download', 0),
                    'need': (row or {}).get('need', 0), 'state': state,
                    'failed': (failed.get(i) or {}).get('reason'),
                    **({'why': row['why']} if row and row.get('why') else {})})
    text = '\n'.join(f"{'[x]' if d['installed'] else '[ ]'} {d['name']} ({_size(d['size'])})"
                     + ('' if d['state'] == 'ok' else f" - {d['state']}") for d in out) \
        or "No DLC for this game."
    _say(as_json, {'dlc': out, 'checked': checked, 'error': error,
                   'running': False}, text + (f"\n{error['message']}" if error else ''))


def _dlc_files_of_others(saved: dict, drop: set) -> set:
    """The paths (case-blind) the game and the DLC that stay own: what a
    removed DLC's file list must not delete."""
    keep = {e.path.casefold() for m in (saved['game'], saved['support']) for e in m.entries}
    for d in saved.get('dlc_installed') or ():
        if d['id'] not in drop:
            keep |= {e.path.casefold() for m in (d['game'], d['support']) for e in m.entries}
    return keep


def _dlc_remove(inst: Installed, saved: dict, ids: list) -> list:
    """Delete the files of DLC `ids` that nothing else owns -> the records
    removed. On the Windows edition a GOG DLC's registry key goes too (one
    admin prompt, only when a key exists)."""
    from nexus import depot
    from .registry import is_native
    from .common import log
    posix = is_native(inst.entry)
    gone = []
    for i in ids:
        rec = next((d for d in saved['dlc_installed'] if d['id'] == i), None)
        if rec is None:
            log.print(f"  [i] {i} isn't installed; nothing to remove.")
            continue
        keep = _dlc_files_of_others(saved, set(ids))
        for m, folder in ((rec['game'], inst.dest), (rec['support'], inst.support_dir or inst.dest)):
            own = [e for e in m.entries if e.path.casefold() not in keep]
            depot.remove(folder, m.only(own), posix=posix)
        if inst.store == 'gog' and inst.entry.get('platform') == 'windows':
            from .uninstall import _remove_gog_keys
            _remove_gog_keys({**inst.entry, 'store_id': i})
        log.print(f"  Removed {rec['name']}.")
        gone.append(rec)
    if gone:
        _dlc_restore(inst, saved, gone, set(ids))
    return gone


def _dlc_restore(inst: Installed, saved: dict, gone: list, drop: set) -> None:
    """A path a removed DLC shared with the game (or a DLC that stays) was left
    on disk with the DLC's content: put the version of whoever still owns it
    back, the later writer of the ones that stay. A failure is said, not
    fatal: Verify puts it right later."""
    from nexus import depot, net
    from .common import log
    adapter = inst.adapter
    stay = [d for d in saved.get('dlc_installed') or () if d['id'] not in drop]
    for kind, folder in (('game', inst.dest), ('support', inst.support_dir or inst.dest)):
        layers = [(None, saved[kind])] + [(d, d[kind]) for d in stay]
        owned = {}                              # (owner id, kind) -> (owner record, [its entries])
        for rec in gone:
            for e in rec[kind].entries:
                if e.kind != 'file':
                    continue
                last = None
                for who, m in layers:
                    hit = next((x for x in m.entries if x.path.casefold() == e.path.casefold()), None)
                    if hit is not None:
                        last = (who, hit)
                if last is not None:
                    owned.setdefault(last[0]['id'] if last[0] else None, (last[0], []))[1].append(last[1])
        for who, entries in owned.values():
            names = ', '.join(x.path for x in entries[:3])
            try:
                if _is_native_entry(inst):
                    _restore_native(inst, saved, who, entries)
                    continue
                m = (who[kind] if who else saved[kind]).only(entries)
                found = depot.verify(folder, m)
                if found:
                    fetch = adapter.dlc_fetcher(who) if who else adapter.fetcher(inst.pid)
                    depot.run(depot.plan(m.only(found), folder), fetch)
                    log.print(f"  Put back {len(found)} shared file{'s' if len(found) != 1 else ''} "
                              f"({names}).")
            except (depot.DepotError, adapter.ERROR, net.NetError, OSError, _Refusal) as e:
                log.print(f"  [!] Couldn't put back the shared files ({names}): {_clean(e)}. "
                          f"Verify and repair the game to fix them.")


def _is_native_entry(inst: Installed) -> bool:
    from .registry import is_native
    return is_native(inst.entry)


def _restore_native(inst: Installed, saved: dict, who, entries: list) -> None:
    """Unpack just `entries` again from their owner's installer (the game's, or
    a DLC's), when the store still has the version that is installed."""
    adapter = inst.adapter
    pid = who['id'] if who else inst.pid
    version = (who.get('version') if who else saved['version']) or ''
    latest = adapter.native_installer(pid, 'en-US' if who else saved['lang'])
    if not latest or latest['version'] != version:
        raise _Refusal("the store has moved on from the version you have", 'gone')
    file = adapter.one_file(latest)
    _unpack_native(SimpleNamespace(skip_disk_check=False), None, adapter, pid, file, version,
                   inst.game_dir, inst.dest, inst.entry.get('display_name') or inst.slug,
                   only={e.path for e in entries}, need=sum(e.size for e in entries))


def _dlc_change(args, base, held: contextlib.ExitStack, add: list, remove: list) -> None:
    """--store-dlc with --add and/or --remove: remove first (it frees room
    and needs no store), then add. The base game stays as it is. A DLC that
    fails to add is recorded (`store_dlc_failed`) and the job fails with its
    reason once the rest is done."""
    from nexus import depot, net, paths
    from . import repack, runner
    from .common import emit_event, existing_ancestor, log, LOG_DIR, Logger, use_logger
    from .registry import is_native, update_registry_entry
    from .repack import InstallReport
    _edition()
    inst = _installed(args.store_dlc)
    _edition(inst)
    adapter, store, slug, entry = inst.adapter, inst.store, inst.slug, inst.entry
    name = entry.get('display_name') or slug
    _hold(held, inst.game_dir, name, entry)
    if entry.get('store_updating'):
        raise _Refusal("Finish the update first", 'busy')
    saved = _load_manifest(inst.game_dir)
    if saved is None:
        saved = _saved_or_resolved(inst)
        saved = _load_manifest(inst.game_dir) or {**saved, 'dlc_installed': []}
    native = is_native(entry)
    rows = None
    have = {d['id'] for d in saved.get('dlc_installed') or ()}
    add = [i for i in add if i not in have]                 # already here: Verify is what repairs
    if add:
        got = _dlc_online(inst, saved)                      # the store first: a refusal costs nothing
        rows, r = (got, None) if native else got
        by_id = {d['id']: d for d in rows}
        for i in add:
            if i not in by_id:
                raise _Refusal(f"{i} isn't a DLC of {name} that you own", 'input')
            if by_id[i]['state'] != 'ok':
                raise _Refusal(f"{by_id[i]['name']} can't be installed here "
                               f"({'not in this version' if by_id[i]['state'] == 'build' else 'nothing to download' if by_id[i]['state'] == 'none' else 'not in the Linux version'})",
                               'unsupported')
    wanted = [d for d in rows or () if d['id'] in add and d['state'] == 'ok']
    content, pre_failed, need = ({}, [], 0)
    if wanted and not native:
        content, pre_failed, need = _dlc_fetch(adapter, r, wanted, inst.dest, inst.support_dir)
    elif wanted:
        need = sum(d['download'] for d in wanted)
    with InstallReport(f'store-{store}-{inst.pid}') as report:
        report.slug = slug
        report.data['update'] = True
        # what a resumed card runs: this command again, not --store-update (pipeline `dlc_args`)
        report.data['dlc_args'] = ['--store-dlc', args.store_dlc,
                                   *(['--add', ','.join(add)] if add else []),
                                   *(['--remove', ','.join(remove)] if remove else [])]
        if wanted and not args.skip_disk_check:
            try:
                free = shutil.disk_usage(existing_ancestor(inst.game_dir)).free
            except OSError:
                free = None
            if free is not None and need > free:
                log.print(f"  [!] The DLC needs {_size(need)}; {_size(free)} is free.")
                repack.refuse_low_disk(report)
        report.begin()
        if args.log or args.debug:
            use_logger(Logger(LOG_DIR / f"{slug}-{datetime.now():%Y%m%d-%H%M%S}.log"))
        log.section(f"Changing DLC for {name}")
        repack._install_session(slug, name, inst.game_dir)
        removed = _dlc_remove(inst, saved, remove) if remove else []
        left = [d for d in saved['dlc_installed'] if d['id'] not in {x['id'] for x in removed}]
        added, failed = [], list(pre_failed)
        if wanted and native:
            report.update(source=store, title=name)
            added, more = _native_dlc(args, report, adapter, wanted, inst.game_dir, inst.dest)
            failed += more
        elif content:
            at = _where(inst.game_dir, slug, store, inst.pid, prefix=bool(entry.get('wine_prefix')))
            fetch_errors = (depot.DepotError, adapter.ERROR, net.NetError, OSError)
            pfx = None
            if at.pfx_needed:
                log.print("\n[1/5] Finding the prefix...")
                pfx = runner.prepare_prefix(inst.game_dir, debug=args.debug)
                if not (pfx.path / 'drive_c').is_dir():
                    log.print("  [!] The prefix isn't there; nothing was downloaded.")
                    sys.exit(1)
            ctx = SimpleNamespace(adapter=adapter, store=store, report=report, pfx=pfx, name=name,
                                  dest=inst.dest, support_dir=inst.support_dir, win=at.win,
                                  game_dir=inst.game_dir, marker=None,
                                  fetch=adapter.fetcher(inst.pid), fetch_errors=fetch_errors,
                                  cache=paths.CACHE_DIR / store / 'redist',
                                  hint="Run it again from the game's Manage page.",
                                  dlc=list(content.values()), old_dlc={}, dlc_only=True)
            _fetch_and_setup(ctx, r, old=(saved['game'], saved['support']),
                             deps_done=set(saved.get('deps') or ()) - {'ISI'})
            added, failed = ctx.dlc_done, failed + ctx.dlc_failed
        parts = [*left, *added]
        ids = {_part(d).id for d in parts}
        if rows is not None:
            pending = _left_out(rows, ids)
        else:                                       # no store asked (a removal alone): what we knew + the removed
            pending = [*(d for d in entry.get('store_dlc_left_out') or ()
                         if isinstance(d, dict) and d.get('id') not in ids),
                       *({'id': d['id'], 'name': d['name']} for d in removed)]
        failed_now = [*(f for f in entry.get('store_dlc_failed') or ()
                        if isinstance(f, dict) and f.get('id') not in ids
                        and f.get('id') not in {x['id'] for x in failed} | set(add)), *failed]
        failed_now = [f for f in _unreadable(saved, failed_now) if f['id'] not in ids]
        if not _write_dlc_record(inst.game_dir, parts, failed_now, pending):
            # the registry stays as it was: it must not say what the list beside the game doesn't
            raise _Refusal("The DLC changed but its list couldn't be saved; run it again "
                           "(or verify the game) to fix that", 'disk')
        update_registry_entry(slug, **{**dict.fromkeys(DLC_KEYS),
                                       **_dlc_fields([_part(d) for d in parts], failed_now, pending)})
        _say_dlc([], added)
        log.print(f"  {name}: added {len(added)}, removed {len(removed)}"
                  + (f", {len(failed)} didn't install" if failed else "") + ".")
        if failed:
            # the job fails (and its card with it, resumable): no "installed" event, no Ready card
            log.close()
            raise _Refusal(f"{_names([{'name': f['name']} for f in failed])} didn't install: "
                           f"{failed[0]['reason']}", 'network')
        report.installed(slug)
        emit_event('installed', {'slug': slug, 'name': name, 'source': args.store_dlc,
                                 'update': True, 'dlc_change': True, 'repack_trashed': False,
                                 'steam_pending': False, 'dlc': [d.name for d in added],
                                 'dlc_removed': [d['name'] for d in removed],
                                 'dlc_failed': failed, 'dlc_left_out': pending})
        log.section("Done!")
        log.close()


def _write_dlc_record(game_dir, parts, failed, left_out) -> bool:
    """The DLC part of the file list kept beside the game, rewritten in place
    (the game's own list stays as it is). False, and said, when the list
    can't be read or written: the caller then leaves the registry as it is,
    so the two never disagree."""
    from nexus import net
    from .common import log
    path = Path(game_dir) / MANIFEST
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
        for key, value in (('dlc_installed', [_dlc_saved(_part(d)) for d in parts]),
                           ('dlc_failed', list(failed)), ('dlc_left_out', list(left_out))):
            if value:
                data[key] = value
            else:
                data.pop(key, None)
        net.write_atomic(path, json.dumps(data))
    except (OSError, ValueError, KeyError, TypeError) as e:
        log.print(f"  [!] Couldn't save the DLC list beside the game ({_clean(e)}).")
        return False
    return True
