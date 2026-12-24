"""The steps a repack install takes on every system (w-307): install.py
(Proton or Wine, into a prefix) and install_win.py (as administrator, into the
folder) call these in their own order and add what only they need. A step that
can't go on says why and exits, as the commands always did."""

import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .common import dir_size_bytes, emit_event, log, LOG_DIR, Logger, make_slug, use_logger


@dataclass
class Job:
    """One install: what is installed, where, and how it was asked for."""
    args: object
    report: 'InstallReport'
    base: Path                  # the install folder games go into
    repack_dir: Path
    size: int                   # the repack's bytes (0: unknown)
    info: dict                  # repack_info: name, slug, version
    name: str
    slug: str
    unattended: bool            # no setup window

    @property
    def game_dir(self) -> Path:
        return self.base / self.slug


def ask(prompt: str) -> str | None:
    """What was typed, lower case; None when nobody can answer."""
    try:
        return input(prompt).strip().lower()
    except (EOFError, KeyboardInterrupt):
        return None


def said_yes(prompt: str) -> bool:
    """A [y/N] question: only a typed yes counts."""
    return ask(prompt) in ('y', 'yes')


def safety_gate(args, repack_dir: Path) -> None:
    """Stop (exit 1) before anything happens when the repack looks tampered
    with, or on Linux is a hypervisor-bypass one (it can't run under Proton;
    without --yes it asks), unless --ignore-safety. Shared by the Linux and
    Windows installs."""
    from nexus import hypervisor, safety
    from nexus.features import has
    hv = hypervisor.in_folder(repack_dir)
    if hv and not has('proton'):
        print(f"  [i] {hypervisor.note()}\n      Steps: {hypervisor.GUIDE}")
    if args.ignore_safety:
        return
    if hv and has('proton'):
        print(f"  [!] {hypervisor.note()}\n      {hypervisor.GUIDE}", file=sys.stderr)
        if args.yes:
            print("      Not installing it. To install it anyway, pass --ignore-safety.",
                  file=sys.stderr)
            sys.exit(1)
        if not said_yes("  Install it anyway? [y/N] "):
            sys.exit(1)
    verdict = safety.check(repack_dir)
    if verdict['verdict'] == 'danger':
        print("  [!] This repack looks tampered with:", file=sys.stderr)
        for f in verdict['findings']:
            if f['level'] == 'danger':
                print(f"      {f['file']}: {f['why']}", file=sys.stderr)
        print("      Not installing it. If you're sure it's fine, pass --ignore-safety.",
              file=sys.stderr)
        sys.exit(1)


def open_repack(args, report: 'InstallReport') -> Path:
    """The repack's folder, checked (it exists, safety_gate); the report begins."""
    repack_dir = Path(args.repack_dir).resolve()
    if not repack_dir.is_dir():
        print(f"Error: '{repack_dir}' is not a directory", file=sys.stderr)
        sys.exit(1)
    safety_gate(args, repack_dir)
    report.begin()
    return repack_dir


def make_job(args, base: Path, report: 'InstallReport', repack_dir: Path,
             slug_for=None) -> Job:
    """The Job for a repack: its name is --name or the repack's own, and
    `slug_for(slug)` may change the slug (Windows folders ignore case).
    Silent by default: FitGirl's Inno installer runs with no window into a
    known folder (see inno_args). --interactive shows the setup window."""
    info = repack_info(repack_dir)
    name, slug = ((args.name, make_slug(args.name)) if args.name
                  else (info['name'], info['slug']))
    report.slug = slug = slug_for(slug) if slug_for else slug
    return Job(args=args, report=report, base=base, repack_dir=repack_dir,
               size=dir_size_bytes(repack_dir), info=info, name=name, slug=slug,
               unattended=args.unattended or (not args.interactive and
                                              load_config().get('unattended', True)))


def start_log(job: Job) -> None:
    """The install's own log (a file with --log or --debug), and its heading."""
    path = None
    if job.args.log or job.args.debug:
        path = LOG_DIR / f"{job.slug}-{datetime.now():%Y%m%d-%H%M%S}.log"
    use_logger(Logger(path))
    log.section("FitGirl Installer")
    log.print(f"  Game:        {job.name}")
    log.print(f"  Slug:        {job.slug}")
    log.print(f"  Source:      {job.repack_dir}")


def verify(job: Job, step: str) -> None:
    """Check the repack's files when --verify asks for it."""
    if not job.args.verify:
        log.print(f"\n[{step}] Skipping file verification (use --verify to enable).")
        return
    log.print(f"\n[{step}] Verifying files...")
    if not verify_bins(job.repack_dir, on_bytes=job.report.verify):
        log.print("\nVerification FAILED. Re-download the corrupted files.")
        sys.exit(1)
    log.print("  All checked files OK.")


def the_setup(job: Job) -> Path:
    setup_exe = find_setup_exe(job.repack_dir)
    if not setup_exe:
        log.print("Error: No setup.exe found in the repack directory.", flush=True)
        sys.exit(1)
    return setup_exe


def check_room(job: Job) -> None:
    """The hard memory and disk checks, right before setup runs."""
    if not preflight_hard_memory_check(skip=job.args.skip_mem_check):
        log.print("\nAborted due to low memory.")
        sys.exit(1)
    if not preflight_hard_disk_check(job.base, job.size, skip=job.args.skip_disk_check):
        refuse_low_disk(job.report)


def move_old_aside(job: Job) -> bool:
    """--force over an existing install: "wipe" without destroying anything
    irrecoverable. Saves may live in the old folder, so it is renamed for the
    user to delete once the fresh install works. Whether it moved one."""
    d = job.game_dir
    if not (job.args.force and d.exists()):
        return False
    aside = d.with_name(f"{d.name}.old-{datetime.now():%Y%m%d-%H%M%S}")
    try:
        d.rename(aside)
    except OSError as e:
        log.print(f"  [!] --force: could not move {d} aside ({e}).")
        sys.exit(1)
    log.print(f"  --force: moved the old install to {aside}")
    return True


def mark_unfinished(job: Job) -> None:
    """Until the game is registered, the folder is an unfinished install that
    the library can resume (same arguments, minus --force: resuming reuses
    what's there) or discard."""
    asked = job.args.repack_dir
    resume = [str(job.repack_dir) if a == asked else a for a in sys.argv[1:] if a != '--force']
    if asked not in sys.argv[1:]:
        resume.insert(0, str(job.repack_dir))
    write_incomplete_marker(job.game_dir, {
        'name': job.name, 'source': str(job.repack_dir), 'argv': resume,
        'started': datetime.now().isoformat(timespec='seconds')})
    _install_session(job.slug, job.name, job.game_dir)


def say_setup_ended(rc: int) -> None:
    if rc == 0:
        log.print("\n  Installer closed.")
    else:
        log.print(f"\n  [!] Installer exited with code {rc} — it may not have finished. "
                  f"Checking for the game anyway...")


def say_found(job: Job, cands: list[tuple[int, Path]], under: Path) -> Path:
    """The game's exe: the largest one. The window shows the runners-up so a
    wrong guess (a launcher, a bundled tool) is one click to fix."""
    exe = cands[0][1]
    log.print(f"  Found: {exe.relative_to(under)}")
    emit_event('exe-candidates', {'slug': job.slug, 'chosen': str(exe), 'candidates': [
        {'path': str(p), 'size': n} for n, p in cands[:3]]})
    return exe


def repack_facts(job: Job) -> dict:
    """What the registry keeps about the repack a game came from."""
    return {'repack_fingerprint': repack_fingerprint(job.repack_dir),
            'repack_version': job.info['version'],
            'repack_source': str(job.repack_dir),
            'repack_installed_at': datetime.now().isoformat(timespec='seconds')}


def finish_repack(job: Job, rc: int, config: dict, steam_pending: bool, bin_name: str) -> None:
    """The repack goes to the Trash when that's wanted and setup ended well;
    then the install is reported as done."""
    trashed = False
    if rc != 0:
        log.print("\n  [!] Setup ended with an error: keeping the repack in case the game "
                  "needs it again.")
    elif job.args.trash_repack or config.get('trash_repack'):
        from nexus import cleanup as C
        try:
            C.trash(job.repack_dir)
            trashed = True
            log.print(f"\nMoved the repack folder to the {bin_name}: {job.repack_dir}")
        except OSError as e:
            log.print(f"\n  [!] Could not move the repack to the {bin_name} ({e}).")
    job.report.installed(job.slug)
    emit_event('installed', {'slug': job.slug, 'name': job.name, 'source': str(job.repack_dir),
                             'repack_trashed': trashed, 'steam_pending': steam_pending})


# Siblings, imported last: they import this module too, and every use
# below is inside a function, so the cycle resolves at call time.
from .config import load_config  # noqa: E402
from .repack import (_install_session, find_setup_exe, InstallReport,  # noqa: E402,F401
    preflight_hard_disk_check, preflight_hard_memory_check, refuse_low_disk,
    repack_fingerprint, repack_info, verify_bins, write_incomplete_marker)
