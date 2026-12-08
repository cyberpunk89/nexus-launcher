"""Games another launcher installed, registered in Nexus where they are
(w-233). Store-generic: a store's source module (sources.ADOPTERS) says what
it can adopt (`adoptable()` -> (found, listed), or None when it can't tell),
and this registers each game where it is. Linux (Heroic's games): through
`importgame.add_in_place` (Nexus's own folder with launch.sh and a `pfx` link
to the other launcher's prefix; uninstall unlinks it and never deletes the
prefix or the game). Windows edition (the Epic Games Launcher's, w-234):
through `install_win.add_in_place_win`; Nexus makes and owns no folder at all.

The other launcher keeps the files and updates them: an adopted entry has
`adopted: <launcher>`, no managed folder, and every pass re-reads what that
launcher has (program, build, arguments follow it); a game the launcher no
longer has is forgotten. Removing an adopted game from Nexus writes it to
the store's adopt-skip list, so the next pass doesn't bring it back."""
from __future__ import annotations

import contextlib
import importlib
import json
import logging
import os
import shutil
import sys
from pathlib import Path
from types import SimpleNamespace

from nexus import features, net, paths
from nexus.sources import ADOPTERS, launcher_name
from .common import path_within

log = logging.getLogger(__name__)


def skip_path(store: str) -> Path:
    return paths.DATA_DIR / store / 'adopt-skip.json'


def skipped(store: str) -> set:
    """The apps the user removed from Nexus that must not be adopted again."""
    try:
        data = json.loads(skip_path(store).read_text(encoding='utf-8'))
        return {str(a) for a in data.get('apps') or ()}
    except (OSError, ValueError, AttributeError, TypeError):
        return set()


def skip(store: str, app: str) -> None:
    apps = sorted(skipped(store) | {str(app)})
    try:
        net.write_atomic(skip_path(store), json.dumps({'v': 1, 'apps': apps}))
    except OSError:
        log.warning("adopt: couldn't write %s", skip_path(store).name)


def overlaps(game_dir: Path, found_dir: Path, exe: Path) -> bool:
    """Nexus's own folder for the game is, holds or sits in the other
    launcher's: adopting it would make uninstall delete the launcher's copy."""
    return (path_within(found_dir, game_dir) or path_within(game_dir, found_dir)
            or path_within(exe, game_dir))


def _owned_here(entries: dict, store: str) -> tuple:
    """(adopted {app: (slug, entry)}, apps Nexus installed itself)."""
    adopted, own = {}, set()
    for slug, e in entries.items():
        if e.get('store') != store or not e.get('store_id'):
            continue
        if e.get('adopted'):
            adopted[str(e['store_id'])] = (slug, e)
        else:
            own.add(str(e['store_id']))
    return adopted, own


def _extra(store: str, f) -> dict:
    return {'local': True, 'import_source': str(f.exe), 'adopted': f.by, 'store': store,
            'store_id': f.app, 'store_build': f.build, 'store_version': f.build,
            'store_platform': 'windows', 'install_dir': str(f.install_dir), **f.extra}


# What a failed or half-made adoption leaves in Nexus's own folder for the game.
_STUB = {'launch.sh', 'pfx', 'version', '.nexus-incomplete'}


def _own_marker(game_dir: Path, exe=None) -> bool:
    """The folder's `.nexus-incomplete` is adoption's own (add_in_place writes
    `import` = the program, never `source` or `argv` as an install does),
    and for `exe` when given."""
    try:
        m = json.loads((game_dir / '.nexus-incomplete').read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return False
    return (isinstance(m, dict) and 'import' in m and 'source' not in m and 'argv' not in m
            and (exe is None or m['import'] == str(exe)))


def is_stub(game_dir: Path, exe=None) -> bool:
    """`game_dir` is a real folder holding at most what an adoption makes. A
    real `pfx` counts only with adoption's own marker: without it this is an
    unfinished install of a store or a repack, and the prefix is its work."""
    try:
        if not game_dir.is_dir() or game_dir.is_symlink():
            return False
        if not set(os.listdir(game_dir)) <= _STUB:
            return False
        pfx = game_dir / 'pfx'
        if pfx.is_dir() and not pfx.is_symlink():
            return _own_marker(game_dir, exe)
        return True
    except OSError:
        return False


def remove_stub(game_dir: Path, exe=None) -> bool:
    """Remove such a folder, links unlinked and never followed (a `pfx` or
    `version` link points into the other launcher's prefix). A real `pfx` is
    removed only for adoption's own marker (its half-made prefix). False, and
    nothing touched, when the folder holds anything else."""
    if not is_stub(game_dir, exe):
        return False
    try:
        for name in os.listdir(game_dir):
            path = game_dir / name
            if path.is_symlink() or path.is_file():
                path.unlink()
            else:
                shutil.rmtree(path)             # a prefix of Nexus's own, half made
        game_dir.rmdir()
    except OSError:
        return False
    return True


def _proton(f):
    """The Proton build the other launcher runs the game with, when Nexus
    has it; else None."""
    from .runner import proton_by_name
    return proton_by_name(f.proton) if f.proton else None


def _adopt_one(store: str, f, args, base: Path, entries: dict) -> 'dict | None':
    from .common import make_slug
    from .importgame import add_in_place
    slug = make_slug(f.title)
    game_dir = Path(base) / slug
    who = launcher_name(f.by)
    if slug in entries:
        print(f"  [i] {f.title}: not adopted ('{slug}' is already in the library).")
        return None
    if not features.has('proton'):
        # The Windows edition: no folder, prefix or launch.sh of Nexus's own;
        # the entry points at the launcher's folder, which uninstall never
        # deletes (even when it is <base>\\<slug>, uninstall._owned_game_dir).
        from .install_win import add_in_place_win
        add_in_place_win(args, f.exe, f.title, slug, Path(base),
                         extra={**_extra(store, f), 'uninstaller': None})
        return {'app': f.app, 'slug': slug, 'title': f.title, 'by': f.by}
    # Their prefix is linked only when Nexus can run the game with the Proton
    # build they use: a different build would upgrade the prefix under them.
    # Without that build the game stays theirs: a fresh prefix of Nexus's own
    # would hide their row and the saves in their prefix with it.
    proton = _proton(f)
    if f.prefix and proton is None:
        print(f"  [i] {f.title}: not adopted ({who} runs it with "
              f"{f.proton or 'plain Wine'}, which Nexus can't use here).")
        return None
    if overlaps(game_dir, f.install_dir, f.exe):
        print(f"  [i] {f.title}: not adopted (its folder would be {who}'s own).")
        return None
    if game_dir.exists() or game_dir.is_symlink():
        if not remove_stub(game_dir, f.exe):    # a stub of an earlier try is reused
            print(f"  [i] {f.title}: not adopted (the folder for '{slug}' is taken).")
            return None
    try:
        add_in_place(args, f.exe, f.title, slug, Path(base), theirs=f.prefix, proton=proton,
                     extra=_extra(store, f))
    except FileExistsError:
        print(f"  [i] {f.title}: not adopted (the folder for '{slug}' is taken).")
        return None                             # someone made it meanwhile: not ours to clear
    except (Exception, SystemExit):
        remove_stub(game_dir, f.exe)            # never a half-made folder in the way
        raise
    return {'app': f.app, 'slug': slug, 'title': f.title, 'by': f.by}


def _same_path(a, b) -> bool:
    """Two spellings of one path (Windows' readlink adds the \\\\?\\ prefix)."""
    def norm(p):
        p = str(p)
        return os.path.normcase(os.path.normpath(p[4:] if p.startswith('\\\\?\\') else p))
    return norm(a) == norm(b)


def _refresh(store: str, f, slug: str, entry: dict) -> bool:
    """Follow the other launcher: its program, build and arguments, the
    Proton build it runs a linked prefix with, and the prefix link when it
    moved (only the link, never what it points at)."""
    from .registry import update_registry_entry
    from .runner import proton_by_name
    want = {k: v for k, v in _extra(store, f).items() if k not in ('local', 'import_source')}
    want['exe'] = str(f.exe)
    for k, v in f.extra.items():                # keep keys this version doesn't know
        if isinstance(v, dict) and isinstance(entry.get(k), dict):
            want[k] = {**entry[k], **v}
    link = Path(entry.get('wine_prefix') or '')
    rewrite = entry.get('exe') != want['exe']
    if link.is_symlink():
        # Their prefix runs with their build only: re-pin when they moved to
        # another one Nexus has; never fall back to a build of Nexus's choice.
        proton = _proton(f)
        if proton is None:
            print(f"  [i] {f.title}: {launcher_name(f.by)} now runs it with "
                  f"{f.proton or 'plain Wine'}, which Nexus can't use here; its launcher "
                  f"stays on {entry.get('proton') or 'the build it had'}.")
            rewrite = False
        elif proton != proton_by_name(entry.get('proton')):
            want['proton'] = proton.parent.name
            rewrite = True
    changed = not all(entry.get(k) == v for k, v in want.items())
    if changed:
        update_registry_entry(slug, **want)
    if rewrite:
        from .storeinstall import _rewrite_launcher
        _rewrite_launcher(slug)
    if f.prefix and link.is_symlink() and not _same_path(os.readlink(link), f.prefix):
        link.unlink()
        link.symlink_to(f.prefix, target_is_directory=True)
        changed = True
    return changed


def _forget(slug: str, base: Path) -> bool:
    """Remove a game the other launcher no longer lists: the same removal as
    an uninstall (folder of Nexus's own, shortcuts, entry), without the
    adopt-skip mark: it may come back."""
    from .registry import registry_get
    from .uninstall import cmd_uninstall
    entry = registry_get(slug) or {}
    own = bool(entry.get('wine_prefix')) and not Path(entry['wine_prefix']).is_symlink()
    try:                                    # an own prefix (no Heroic Proton) is Nexus's: keep the saves
        cmd_uninstall(Path(base), slug, yes=True, adopted_skip=False, save_backup=own)
    except SystemExit:
        pass                                # Steam is running with its shortcut: next time
    return registry_get(slug) is None


def adopt(store: str, args, base) -> dict:
    """One pass for `store`: adopt what the other launcher has and Nexus
    doesn't, refresh adopted ones, forget those the launcher no longer
    lists. -> {'adopted', 'refreshed', 'forgotten'} (lists). Never raises:
    the sync's reply always comes. Does nothing when the store's source
    can't tell what is installed (no Heroic on Linux, no Epic Games
    Launcher on the Windows edition)."""
    out = {'adopted': [], 'refreshed': [], 'forgotten': []}
    try:
        _pass(store, args, base, out)
    except (Exception, SystemExit) as e:
        log.warning("adopt %s: %s", store, type(e).__name__)
    return out


def _pass(store: str, args, base, out: dict) -> None:
    from .registry import load_registry
    mod = ADOPTERS.get(store)
    if not mod:
        return
    got = importlib.import_module(mod).adoptable()
    if got is None:
        return
    found, listed = got
    entries = load_registry()['games']
    adopted, own = _owned_here(entries, store)
    have = {f.app: f for f in found}
    # The other launcher has its own shortcuts: no Steam shortcut or menu entry
    # of Nexus's on top (the artwork is still fetched).
    sub = SimpleNamespace(**{**vars(args), 'defer_steam': True, 'no_heroic': True,
                             'no_steam': True, 'no_desktop': True})
    with contextlib.redirect_stdout(sys.stderr):    # the sync's stdout is the reply
        for app, (slug, entry) in adopted.items():
            try:
                f = have.get(app)
                if f is None:
                    # Listed but not usable now (drive unplugged, odd record): keep it.
                    if app not in listed and _forget(slug, base):
                        out['forgotten'].append(slug)
                elif _refresh(store, f, slug, entry):
                    out['refreshed'].append(slug)
            except (Exception, SystemExit) as e:
                log.warning("adopt %s: %s not updated (%s)", store, app, type(e).__name__)
        gone = skipped(store)
        for app, f in have.items():
            if app in adopted or app in own or app in gone:
                continue
            try:
                done = _adopt_one(store, f, sub, base, load_registry()['games'])
            except (Exception, SystemExit) as e:
                log.warning("adopt %s: %s failed (%s)", store, app, type(e).__name__)
                continue
            if done:
                out['adopted'].append(done)
