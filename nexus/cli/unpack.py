"""Unpacking a GOG offline installer with innoextract instead of running it
in Wine: faster, quieter and with a real percent bar. Opt-in ([install]
unpack = "extract"); on any trouble the installer is run as it always was.

    choose(info, mode, tool) -> (method, reason)     'extract' | 'run'
    install(...) -> Outcome                            only caller: cmd_import

Linux only by construction: tools.innoextract() finds nothing on Windows, so
choose() answers 'run' there."""

import json
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from nexus import platform, tools

from .common import log, run, win_path
from .repack import exe_candidates, InstallProgress, proton_ships
from .runner import run_windows_tools, Tool

# Inno 6.1 and older read on every innoextract; 6.2 and newer need 1.10+.
_OLD_INNO = (6, 1)


def _version(text: str) -> tuple:
    return tuple(int(p) for p in re.findall(r'\d+', text or '')[:3])


def choose(info, mode: str, tool: dict | None) -> tuple[str, str]:
    """How to install `info`: ('extract', '') or ('run', why not). Extract
    needs the opt-in, a GOG Inno installer with all its parts and an install
    script (its header names the script interpreter), and an innoextract
    that can read it."""
    if mode != 'extract':
        return 'run', ''
    if info.kind != 'inno':
        return 'run', 'not an Inno Setup installer'
    if info.custom_unpacker:
        return 'run', 'it has a custom unpacker'
    if info.missing_parts != ():
        return 'run', 'missing parts'
    if not info.gog_id or not info.isi:
        return 'run', 'no GOG install script'
    if tool is None:
        return 'run', 'innoextract not found'
    ver = _version(info.inno_version)
    if not tool.get('full') and ver > _OLD_INNO:
        return 'run', f"Inno {'.'.join(map(str, ver[:2]))} needs innoextract 1.10+"
    return 'extract', ''


_UNITS = {'': 1, 'b': 1, 'bytes': 1, 'kib': 1 << 10, 'mib': 1 << 20, 'gib': 1 << 30,
          'tib': 1 << 40}
# innoextract 1.9 lists ' - "name" (367 KiB)'; newer builds ' - "name" - 1.5 MiB'.
_SIZE_RE = re.compile(r'(?:\s-\s|\()([\d.,]+)\s*(bytes|[KMGT]?i?B)?\)?\s*$', re.I)
# ' - en-US' (1.9) or ' - en: English'
_LANG_RE = re.compile(r'^\s*-\s*([\w.@-]+)\s*(?::\s*(.*?))?\s*$')
# Inno constants innoextract writes as top-level folders; everything else at
# the top is the game ({app}), which 1.9 writes there directly.
_CONSTS = {'app', 'commonappdata', 'userappdata', 'localappdata', 'tmp', 'sys', 'syswow64',
           'win', 'fonts', 'userdocs', 'commondocs', 'userdesktop', 'commondesktop'}


def _tool(tool: dict, *args: str) -> str:
    """innoextract's stdout for a listing call ('' when it can't be run)."""
    try:
        r = subprocess.run([tool['path'], *args], capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.TimeoutExpired):
        return ''
    return r.stdout if r.returncode == 0 else ''


def _language(tool: dict, setup: Path, lang: str) -> str | None:
    """The installer's language id for the user's language (en-US -> en),
    else English, else None (no flag: innoextract takes them all)."""
    found = [m.groups() for line in _tool(tool, '--list-languages', str(setup)).splitlines()
             if (m := _LANG_RE.match(line))]
    ids = {i.lower(): i for i, _ in found}
    want = str(lang or 'en').replace('_', '-').lower()
    for key in (want, want.split('-')[0]):
        if key in ids:
            return ids[key]
    for i, name in found:
        if (name or '').lower() == 'english' or i.lower().startswith('en'):
            return i
    return None


def _expected(tool: dict, setup: Path, code: str | None = None) -> int | None:
    """What extracting will write, in bytes, from the file listing for the
    same language (None when the listing can't be read)."""
    total = 0
    for line in _tool(tool, '-l', '-m', *(['--language', code] if code else []),
                      str(setup)).splitlines():
        m = _SIZE_RE.search(line)
        if m:
            try:
                total += int(float(m.group(1).replace(',', '')) * _UNITS.get(
                    (m.group(2) or '').lower(), 0))
            except ValueError:
                pass
    return total or None


def _merge(src: Path, dst: Path) -> None:
    """Move the tree `src` into `dst`, merging folders, replacing files."""
    dst.mkdir(parents=True, exist_ok=True)
    for item in src.iterdir():
        goal = dst / item.name
        if item.is_dir() and not item.is_symlink() and goal.is_dir():
            _merge(item, goal)
        else:
            if goal.is_dir() and not goal.is_symlink():
                shutil.rmtree(goal)
            else:
                goal.unlink(missing_ok=True)
            shutil.move(str(item), str(goal))


def _game_items(tmp: Path) -> list:
    """The top-level entries of the unpacked tree that are the game itself."""
    try:
        return sorted(p for p in tmp.iterdir() if p.name.lower() not in _CONSTS)
    except OSError:
        return []


def _has_program(tmp: Path, top: list) -> bool:
    if top:
        return any(exe_candidates(p) if p.is_dir() else p.suffix.lower() == '.exe'
                   for p in top)
    return bool(exe_candidates(tmp / 'app'))


def _extract(setup: Path, tool: dict, *, game_dir: Path, target: Path, pfx: Path,
             lang: str) -> str | None:
    """Unpack `setup` into <game_dir>/.unpack, check there is a game in it,
    and only then move app/ to `target` and commonappdata/ into the prefix's
    ProgramData. Returns why it failed (leaving nothing behind), or None; on
    success .unpack stays for the post steps and the caller removes it."""
    tmp = game_dir / '.unpack'
    shutil.rmtree(tmp, ignore_errors=True)
    ok = False
    try:
        code = _language(tool, setup, lang)
        cmd = [tool['path'], '-e', '-m', '-s', '-d', str(tmp),
               *(['--language', code] if code else []), str(setup)]
        walker = InstallProgress(tmp, expected=_expected(tool, setup, code), backoff=False)
        walker.start()
        why = None
        try:
            rc = run(cmd, capture=True)
            if rc != 0:
                why = f"it exited with code {rc}"
        except OSError as e:
            why = f"it could not start ({e.strerror or e})"
        finally:
            walker.stop()
        top = _game_items(tmp) if why is None else []
        if why is None and not top and not (tmp / 'app').is_dir():
            why = "it found no game files"
        elif why is None and not _has_program(tmp, top):
            why = "it found no game program"
        if why is None:
            try:
                shutil.rmtree(target, ignore_errors=True)
                target.parent.mkdir(parents=True, exist_ok=True)
                if top:              # 1.9: {app} at the top, app/ holds extras
                    target.mkdir()
                    for item in top:
                        shutil.move(str(item), str(target / item.name))
                    if (tmp / 'app').is_dir():
                        _merge(tmp / 'app', target)
                else:
                    shutil.move(str(tmp / 'app'), str(target))
                if (tmp / 'commonappdata').is_dir():
                    _merge(tmp / 'commonappdata', pfx / 'drive_c' / 'ProgramData')
            except OSError as e:
                shutil.rmtree(target, ignore_errors=True)
                return f"it could not move the files ({e.strerror or e})"
        ok = why is None
        return why
    finally:
        if not ok:
            shutil.rmtree(tmp, ignore_errors=True)


_REDIST_DIR = re.compile(r'^_{1,2}(?:common)?redist$', re.I)


def _post_steps(tmp: Path, *, gog_id: str, target: Path, pfx, lang: str,
                win_target: str) -> None:
    """What the installer would run after copying files: GOG's install script
    interpreter (registry keys, runtimes), from the unpacked tree. The
    redistributables Proton brings are skipped; the others are named and not
    run (a setup window with no switches could wait forever). A failure is a
    warning, never a reason to run the installer."""
    from nexus.sources.gog_content import isi_args
    exes = [(p, p.relative_to(root).parts) for root in (tmp, target) if root.is_dir()
            for p in root.rglob('*') if p.suffix.lower() == '.exe' and p.is_file()]
    isi = next((p for p, _ in exes if p.name.lower() == 'scriptinterpreter.exe'), None)
    ships = pfx.runner in ('umu', 'proton')
    for p, parts in sorted(exes):
        if (p is isi or not any(_REDIST_DIR.match(part) for part in parts)
                or any(part.lower() == 'isi' for part in parts)):
            continue
        if ships and proton_ships(p.name):
            continue
        log.print(f"  {p.name}: not run (it needs switches Nexus does not know)")
    if isi is None:
        return
    try:
        info = json.loads((target / f'goggame-{gog_id}.info').read_text(encoding='utf-8-sig'))
    except (OSError, ValueError):
        info = {}
    info = info if isinstance(info, dict) else {}
    args = isi_args(gog_id, build=info.get('buildId', ''), version=info.get('version', ''),
                    lang=lang, game_win=win_target, support_win=win_target)
    done = run_windows_tools([Tool('GOG setup script', isi, args, key='ISI')], pfx)
    if done.get('ISI', 0) != 0:
        log.print("  [!] GOG's setup script did not finish cleanly; the game may still work.")


@dataclass
class Outcome:
    method: str          # 'extract' | 'run'
    ok: bool             # extract: the game is in place; run: the installer was not run here
    reason: str = ''


_LOOKUP = object()


def install(src: Path, info, *, target: Path, game_dir: Path, pfx, mode: str,
            lang: str = 'en-US', tool=_LOOKUP) -> Outcome:
    """Try to put the game at `target` by unpacking `src`. ok is False with
    method 'run' when the caller should run the installer as usual (not
    chosen, or the unpack failed: the reason says which)."""
    if tool is _LOOKUP:
        tool = tools.innoextract() if mode == 'extract' else None
    method, why = choose(info, mode, tool)
    if method != 'extract':
        return Outcome('run', False, why)
    log.print(f"  Unpacking with innoextract {tool.get('version') or ''}".rstrip() + "...")
    why = _extract(src, tool, game_dir=game_dir, target=target, pfx=pfx.path, lang=lang)
    if why:
        log.print(f"  innoextract: {why}; running the installer instead")
        return Outcome('run', False, why)
    try:
        _post_steps(game_dir / '.unpack', gog_id=info.gog_id, target=target, pfx=pfx,
                    lang=lang, win_target=win_path(target, pfx.path))
    finally:
        shutil.rmtree(game_dir / '.unpack', ignore_errors=True)
    return Outcome('extract', True)
