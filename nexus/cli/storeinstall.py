"""Install a game from a store's own servers (w-205 the plan, w-206 the
install; GOG's is the first). The store side is an adapter module with
`resolve(id)` (what an install takes), `fetcher(id, deps=)`, `redist_manifest`,
`setup_steps`, `launch_exe` and `ERROR` (what it raises); the engine is
nexus/depot.py and the programs run through nexus/cli/runner.py. Epic plugs in
by adding its module to ADAPTERS. Internal: the app runs it
(--store-install gog:<id>); --dry-run asks the store for nothing signed and
writes nothing. Linux only: Windows refuses (a dry run still works).

Nothing signed (a download address, a token) is ever printed, logged or put
in the unfinished-install marker; errors name the status only."""

import importlib
import re
import shlex
import shutil
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

from .stores import _fail, _say

ADAPTERS = {'gog': 'nexus.sources.gog_content'}
_SPEC = re.compile(r'([a-z]+):(\d{1,20})')


class _Refusal(Exception):
    def __init__(self, message: str, kind: str = 'input'):
        super().__init__(message)
        self.kind = kind


def _size(n: int) -> str:
    for unit, step in (('GB', 1e9), ('MB', 1e6), ('KB', 1e3)):
        if n >= step:
            return f"{n / step:.1f} {unit}"
    return f"{n} bytes"


def _resolved(spec: str, base, name: str | None):
    """(store, adapter, Resolved, slug, game_dir) for `spec`; _Refusal when
    it can't be installed. Asks the store for nothing signed."""
    from .common import make_slug
    m = _SPEC.fullmatch(spec or '')
    if not m or m.group(1) not in ADAPTERS:
        raise _Refusal(f"Not a store game: {spec!r}. Write it like gog:<product id>.")
    adapter = importlib.import_module(ADAPTERS[m.group(1)])
    try:
        r = adapter.resolve(m.group(2))
    except adapter.ERROR as e:
        raise _Refusal(_clean(str(e)), getattr(e, 'kind', 'network')) from None
    slug = make_slug(name or r.title)
    return m.group(1), adapter, r, slug, Path(base) / slug


def _plan(spec: str, base, name: str | None = None) -> dict:
    from nexus import depot
    from .common import existing_ancestor
    store, adapter, r, _slug, dest = _resolved(spec, base, name)
    try:
        plan = depot.plan(r.game, dest)               # a plan only: creates nothing
    except depot.DepotError:
        raise _Refusal("The store's file list for that game can't be installed safely",
                       'manifest') from None
    try:
        free = shutil.disk_usage(existing_ancestor(dest)).free
    except OSError:
        free = None
    return {'store': store, 'id': r.pid, 'title': r.title, 'build': r.build,
            'version': r.version, 'lang': r.lang, 'dest': str(dest), 'files': plan.files_total,
            'download': plan.download, 'size': r.size, 'need': plan.need, 'free': free,
            'short_by': plan.short_by(free) if free is not None else 0,
            'support_files': sum(e.kind == 'file' for e in r.support.entries),
            'script': r.script,
            'dependencies': [{'id': d['id'], 'name': d['name'], 'size': d['size']}
                             for d in r.dependencies]}


def _clean(text: str) -> str:
    """`text` with anything that looks like an address gone: whatever an
    error carried, it is never printed."""
    return re.sub(r'\S*://\S*|\?\S*', 'an address', str(text))


def _text(p: dict) -> str:
    lines = [f"{p['title']} ({p['store']}:{p['id']}), build {p['build']}, version {p['version']}, "
             f"{p['lang']}",
             f"Install to {p['dest']}",
             f"{p['files']} files: download {_size(p['download'])}, "
             f"{_size(p['size'])} on disk"]
    if p['free'] is not None:
        lines.append(f"Free space {_size(p['free'])}" + (f", short by {_size(p['short_by'])}"
                                                         if p['short_by'] else ""))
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
            plan = _plan(args.store_install, base, args.name)
            _say(as_json, plan, _text(plan))
        else:
            _install(args, base)
    except _Refusal as e:
        _fail(as_json, e)


class _Meter:
    """Progress of one depot.run, as the `download` event and the progress
    file, at most twice a second (it is called from the download threads)."""

    def __init__(self, report):
        from .common import emit_event
        self.report, self.emit, self.at, self.last = report, emit_event, 0.0, None
        self.lock = threading.Lock()

    def __call__(self, p) -> None:
        with self.lock:
            now = time.monotonic()
            if now - self.at < 0.5 and p.downloaded < p.download_total:
                return
            if (p.downloaded, p.download_total) == self.last:
                return
            self.at, self.last = now, (p.downloaded, p.download_total)
            self.emit('download', {'done': p.downloaded, 'total': p.download_total})
        self.report.update(downloaded=p.downloaded, download_total=p.download_total,
                           files_done=p.files_done, files_total=p.files_total)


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


def _fatal(report, e, what: str) -> None:
    """The install stops here; what is done stays for the resume."""
    from .common import log
    from nexus import depot
    kind = getattr(e, 'kind', 'network')
    log.print(f"\n  [!] {what}: {_clean(e)}")
    log.print("      Resume it from the library, or discard it there.")
    report.failed('disk' if kind == 'disk' else 'error')
    sys.exit(1)


def _install(args, base) -> None:
    from nexus import depot, features, net, paths, platform, torrent
    from . import repack, runner
    from .config import load_config
    from .common import emit_event, existing_ancestor, log, LOG_DIR, Logger, use_logger, win_path
    from .registry import registry_get
    from .snapshots import make_game_dir
    from .repack import InstallReport, proton_ships
    if not features.has('proton'):
        raise _Refusal("Installing from a store isn't available on Windows yet", 'unsupported')
    spec = args.store_install
    store, adapter, r, slug, game_dir = _resolved(spec, base, args.name)
    name = args.name or r.title
    pfx_dir = game_dir / 'pfx'
    dest = repack.silent_target(pfx_dir, slug)
    support_dir = pfx_dir / 'drive_c' / 'nexus' / f'{store}-support' / r.pid
    cache = paths.CACHE_DIR / store / 'redist'

    def cached(dep) -> Path:
        return cache / f"{re.sub(r'[^A-Za-z0-9_.-]', '_', dep['id'])}-{dep['manifest'][:12]}"

    try:
        game_plan = depot.plan(r.game, dest)
        support_plan = depot.plan(r.support, support_dir)
    except depot.DepotError:
        raise _Refusal("The store's file list for that game can't be installed safely",
                       'manifest') from None
    likely = runner.select_runner(load_config().get('runner', 'auto'), runner.find_proton())

    def ships(dep, kind) -> bool:
        """Proton brings this redistributable (the script interpreter always runs)."""
        return (kind in ('umu', 'proton') and not dep['in_game']
                and proton_ships(Path(dep['exe'].replace('\\', '/')).name))

    need = game_plan.need + support_plan.need + sum(
        d['size'] for d in r.dependencies
        if d['exe'] and not ships(d, likely) and not cached(d).is_dir())
    fetch_errors = (depot.DepotError, adapter.ERROR, net.NetError, OSError)
    with InstallReport(f'store-{store}-{r.pid}') as report:
        report.slug = slug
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
        if marker is None:
            if make_game_dir(game_dir):
                log.print("  Filesystem: a btrfs subvolume (snapshots can undo updates)")
            marker = {'name': name, 'source': spec, 'done': [],
                      'argv': ['--store-install', spec, '--yes',
                               *(['--name', args.name] if args.name else [])],
                      'started': datetime.now().isoformat(timespec='seconds')}
            repack.write_incomplete_marker(game_dir, marker)
        else:
            log.print("  Resuming an unfinished install.")
        repack._install_session(slug, name, game_dir)

        log.print("\n[1/5] Setting up the prefix...")
        pfx = runner.prepare_prefix(game_dir, debug=args.debug)
        if not (pfx.path / 'drive_c').is_dir():
            log.print("  [!] The prefix wasn't made; nothing was downloaded.")
            sys.exit(1)
        log.print(f"  Runner:      {pfx.label}")
        game_plan = depot.plan(r.game, dest)
        support_plan = depot.plan(r.support, support_dir)

        meter = _Meter(report)
        report.update(source=store, title=name)
        report.stage('download', "Downloading the game")
        log.print(f"\n[2/5] Downloading {name} ({_size(game_plan.download)})...")
        try:
            depot.run(game_plan, fetch, progress=meter)
        except fetch_errors as e:
            _fatal(report, e, "The download stopped")
        log.print("  Done.")

        log.print("\n[3/5] Downloading what setup needs...")
        try:
            depot.run(support_plan, fetch, progress=meter)
        except fetch_errors as e:
            _fatal(report, e, "The download stopped")
        tools, dep_plans, dep_fetch = [], {}, None
        others = [k for k in torrent.load_progress()
                  if k.startswith('store-') and k != f'store-{store}-{r.pid}']
        for dep in r.dependencies:
            if not dep['exe']:
                continue
            if ships(dep, pfx.runner):
                log.print(f"  {dep['name']}: Proton brings it, skipped.")
                continue
            try:
                m = adapter.redist_manifest(dep)
                folder = cached(dep)
                cache.mkdir(parents=True, exist_ok=True)
                with platform.file_lock(folder.with_name(folder.name + '.lock')):
                    plan = depot.plan(m, folder, old=m)    # what another install fetched counts
                    if plan.pending:
                        dep_fetch = dep_fetch or adapter.fetcher(deps=True)
                        log.print(f"  {dep['name']} ({_size(plan.download)})...")
                        depot.run(plan, dep_fetch, progress=meter)
                if not others:                             # nobody else may be using an old one
                    stem = re.escape(folder.name.rsplit('-', 1)[0])
                    for old in cache.iterdir():
                        if old != folder and re.fullmatch(stem + '-[0-9a-f]{12}', old.name):
                            shutil.rmtree(old, ignore_errors=True)
            except fetch_errors as e:
                log.print(f"  [!] {dep['name']} wasn't fetched: {_clean(e)}")
                continue
            dep_plans[dep['id']] = plan
            if not dep['in_game']:
                exe = _find(plan, dep['exe'])
                if exe is not None:
                    args_ = [a.strip('"') for a in shlex.split(dep['args'], posix=False)]
                    tools.append(runner.Tool(dep['name'], exe, args_, key=dep['id']))

        log.print("\n[4/5] Running setup...")
        report.stage('install', "Installing")
        for step in adapter.setup_steps(r, game_win=win_path(dest, pfx.path),
                                        support_win=win_path(support_dir, pfx.path),
                                        lang=r.lang):
            plan = dep_plans.get(step['dep']) if step['dep'] else game_plan
            exe = _find(plan, step['exe']) if plan else None
            if exe is None:
                log.print(f"  [!] {step['name']} wasn't found; skipping it.")
                continue
            tools.append(runner.Tool(step['name'], exe, step['args'], key=step['name']))
        done = set(marker.get('done') or ())
        tools = [t for t in tools if (t.key or t.name) not in done]

        def finished(key, rc):
            if rc != 0:
                log.print(f"  [!] {key} exited {rc}; the game may still run.")
                return
            done.add(key)                                  # kept now: a kill can't redo it
            marker['done'] = sorted(done)
            repack.write_incomplete_marker(game_dir, marker)
        if tools:
            runner.run_windows_tools(tools, pfx, on_done=finished)

        log.print("\n[5/5] Looking for the game's program...")
        report.stage('finish', "Adding to your launchers")
        game_exe = adapter.launch_exe(r, dest)
        if game_exe is None:
            cands = repack.exe_candidates(dest) or repack.exe_candidates(pfx.path / 'drive_c')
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
        log.print(f"  Found: {game_exe.relative_to(pfx.path)}")
        from .install import _finish_install
        finished = _finish_install(
            args, slug=slug, display_name=name, game_dir=game_dir, wine_prefix=pfx.path,
            game_exe=game_exe, install_base=Path(base), runner=pfx.runner, proton=pfx.proton,
            extra={'local': True, 'store': store, 'store_id': r.pid, 'store_build': r.build,
                   'store_version': r.version, 'store_lang': r.lang,
                   'store_platform': 'windows'})
        report.installed(slug)
        emit_event('installed', {'slug': slug, 'name': name, 'source': spec,
                                 'repack_trashed': False,
                                 'steam_pending': finished['steam_pending']})
        log.section("Done!")
        log.print(f"  {name} is in your library. Launch script: {finished['launch']}")
        log.close()
