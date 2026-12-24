"""Is a newer Nexus release out? One anonymous request a day to GitHub's API
for the public nexus-launcher repo's latest release:

    [updates]
    check = false               # never ask (default: true)
    github_token = "ghp_..."    # optional: sent if set (higher rate limit)

The answer is cached for a day (net.cached_json), so the window start-up
check is one request a day at most; Settings' "Check for updates" skips the
cache (force=True). The notice links to the release page (Windows: straight
to the installer), except on the installed Windows edition and in an
AppImage (in_app(); nexus/appimage.py puts the new file in place):
there Update downloads the release's Setup exe to the cache (fetch(),
checked against the release's SHA256SUMS; `nexus-cli --update-fetch` does
it as a job) and "Restart to update" runs it silently (install_argv()),
which closes Nexus and starts it again (nexus.iss, /RELAUNCH). A portable
zip copy and a Windows source checkout keep the link. On Linux a clean git
clone at a release tag or on main updates from git (git_copy() and below,
w-168); any other Linux copy keeps the link, with the reason.

After an update, the window shows that version's "What's new" once: a few
short cards bundled in nexus/data/whats_new.json (the release writes them),
so it needs no request and works offline."""

import contextlib
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
import tomllib
from pathlib import Path
from urllib.parse import unquote

from . import __version__, appimage, configfile, net, platform
from .configfile import as_bool
from .features import has
from .icons import ICONS
from .paths import CACHE_DIR, CONFIG_PATH, DATA_DIR

REPO = 'cyberpunk89/nexus-launcher'
API = f'https://api.github.com/repos/{REPO}/releases/latest'
CACHE = CACHE_DIR / 'update-check.json'
MAX_AGE = 24 * 3600
INSTALLER = re.compile(r'-Setup-[0-9][^/]*\.exe$')    # what build-windows.yml uploads
APPIMAGE = re.compile(r'-[0-9][^/]*-x86_64\.AppImage$')   # build-linux.yml's
SUMS = 'SHA256SUMS'                             # what packaging/release.py attaches
DOWNLOADS = CACHE_DIR / 'update'                # the downloaded Setup, until the next one
INSTALL_LOG = CACHE_DIR / 'update-install.log'
SUMS_LIMIT, SETUP_LIMIT = 64 << 10, 1 << 30
# Inno Setup with no window or question; CLOSEAPPLICATIONS closes a running
# Nexus (and its agent), RELAUNCH is ours: nexus.iss starts Nexus again.
SILENT = ('/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART', '/CLOSEAPPLICATIONS', '/RELAUNCH')
NOTES = Path(__file__).parent / 'data' / 'whats_new.json'
NOTES_MAX, NOTE_LEN, TITLE_LEN = 6, 140, 40
KINDS = ('new', 'improved', 'fixed')            # the What's new groups, in order


def _settings() -> dict:
    """The [updates] table of config.toml ({} when missing or unreadable)."""
    return configfile.table('updates', CONFIG_PATH)


def enabled() -> bool:
    """[updates] check: on unless set to false."""
    return as_bool(_settings().get('check'))


def token() -> str:
    """[updates] github_token from config.toml ('' = unset)."""
    t = _settings().get('github_token')
    return t.strip() if isinstance(t, str) else ''


def parse(version: str) -> tuple[int, ...]:
    """'v1.2.3' -> (1, 2, 3); () when it isn't a dotted number."""
    out = []
    for part in str(version).strip().lstrip('vV').split('-')[0].split('.'):
        if not part.isdigit():
            return ()
        out.append(int(part))
    return tuple(out)


def _https(url) -> bool:
    return isinstance(url, str) and url.startswith('https://')


def _latest(tok: str) -> dict:
    """The latest release as {'tag', 'url', 'installer', 'appimage', 'sums'}
    (the token is never cached): the download links of the Windows setup, the
    Linux AppImage and their SHA256SUMS ('' when the release has none)."""
    headers = {'Authorization': f'Bearer {tok}'} if tok else {}
    data = json.loads(net.get(API, timeout=10, headers=headers))
    assets = [a for a in data.get('assets') or []
              if isinstance(a, dict) and _https(a.get('browser_download_url'))]
    setup, image = (next((str(a['browser_download_url']) for a in assets
                          if kind.search(str(a.get('name')))), '')
                    for kind in (INSTALLER, APPIMAGE))
    sums = next((str(a['browser_download_url']) for a in assets if a.get('name') == SUMS), '')
    return {'tag': str(data['tag_name']), 'url': str(data['html_url']), 'installer': setup,
            'appimage': image, 'sums': sums}


def _current_schema(rel) -> bool:
    """A cached answer from before 'appimage' was kept is refetched (and
    still served when that fails)."""
    return isinstance(rel, dict) and 'appimage' in rel


def last_checked() -> float | None:
    """When the answer was last fetched (epoch seconds), None if never."""
    try:
        return CACHE.stat().st_mtime
    except OSError:
        return None


def check(current: str = __version__, force: bool = False) -> dict:
    """{'state', 'version', 'url'}: state is 'off' ([updates] check = false,
    no request), 'failed' (no answer), 'current' or 'available'. force=True
    skips the daily cache, and a failed forced check isn't covered by an old
    answer. 'url' is the Windows installer when the release has one, else
    the release page. 'available' also carries 'page' (the release page),
    'installer' and 'sums' (what fetch() needs; '' when missing), and where
    has('git_update') 'git': git_copy(), whether this clone updates itself."""
    if not enabled():
        return {'state': 'off'}
    tok = token()
    fetched = []

    def fetch():
        fetched.append(_latest(tok))
        return fetched[0]
    rel = net.cached_json(CACHE, MAX_AGE, fetch, refresh=force, valid=_current_schema)
    if (force and not fetched) or not isinstance(rel, dict):
        return {'state': 'failed'}
    new, cur = parse(rel.get('tag', '')), parse(current)
    url = rel.get('url')
    if not new or not cur or not _https(url):
        return {'state': 'failed'}
    if new <= cur:
        return {'state': 'current', 'version': '.'.join(map(str, cur))}
    page = url
    setup = rel.get('appimage' if appimage.image() else 'installer')
    setup = setup if _https(setup) else ''
    if not has('proton') and setup:                             # the Windows edition
        url = setup
    out = {'state': 'available', 'version': '.'.join(map(str, new)), 'url': url,
           'page': page, 'installer': setup,
           'sums': rel.get('sums') if _https(rel.get('sums')) else ''}
    if has('git_update') and not in_app():      # Linux: can this clone update itself?
        out['git'] = git_copy()
    return out


def available(current: str = __version__, force: bool = False) -> dict | None:
    """{'version', 'url', 'page', 'installer', 'sums'} (and on Linux 'git',
    git_copy()) when a newer release exists, else None. With [updates]
    check = false: None, with no request."""
    r = check(current, force)
    return {k: r[k] for k in ('version', 'url', 'page', 'installer', 'sums', 'git') if k in r} \
        if r['state'] == 'available' else None


# ---- updating in place (the installed Windows edition, an AppImage) ----

class UpdateError(Exception):
    """Why the update couldn't be downloaded or checked, said for people."""


def in_app(exe: str | None = None) -> bool:
    """Whether this copy replaces itself with a download: the Windows edition
    as its Setup installed it (Inno leaves unins000.exe beside the exe), or
    an AppImage in a folder we can write to. A portable zip and a Windows
    source checkout keep the release link; a git clone has git_copy()."""
    app = appimage.image()
    if app is not None:
        return appimage.writable(app)
    if has('proton') or not (exe or getattr(sys, 'frozen', False)):
        return False
    try:
        return any(Path(exe or sys.executable).parent.glob('unins*.exe'))
    except OSError:
        return False


def sha256(path) -> str:
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


def expected_sum(text: str, name: str) -> str:
    """`name`'s hash in a SHA256SUMS file ('<hex>  <name>' or '<hex> *<name>'
    per line), lower-case; '' when it isn't listed."""
    for line in text.splitlines():
        parts = line.strip().split(None, 1)
        if len(parts) == 2 and parts[1].lstrip('*') == name \
                and re.fullmatch(r'[0-9a-fA-F]{64}', parts[0]):
            return parts[0].lower()
    return ''


def _remove_downloads(keep: str = '') -> None:
    """Remove the downloaded installers but `keep`. One that can't be
    removed (Windows, still in use) is left for the next time."""
    for old in DOWNLOADS.glob('*') if DOWNLOADS.is_dir() else ():
        if old.name != keep and old.is_file():
            with contextlib.suppress(OSError):
                old.unlink(missing_ok=True)


def fetch(rel: dict, progress=None) -> tuple[Path, str]:
    """Download the release's Setup exe (or AppImage) into DOWNLOADS and check it against
    the release's SHA256SUMS: (path, sha256). A copy already there with the
    right hash isn't downloaded again; a mismatch is deleted and refused.
    Older downloads go. Raises UpdateError."""
    url, sums_url = rel.get('installer'), rel.get('sums')
    if not _https(url) or not _https(sums_url):
        raise UpdateError("This release has no installer with checksums to update from.")
    name = unquote(url.rsplit('/', 1)[-1])
    if not (APPIMAGE if appimage.image() else INSTALLER).search(name) or '/' in name or '\\' in name:
        raise UpdateError(f"Unexpected installer name: {name}")
    try:
        want = expected_sum(net.get(sums_url, timeout=20, limit=SUMS_LIMIT)
                            .decode('utf-8', 'replace'), name)
    except net.NetError as e:
        raise UpdateError(f"Couldn't get the release's checksums ({e}).") from None
    if not want:
        raise UpdateError(f"The release's {SUMS} doesn't list {name}.")
    dest = DOWNLOADS / name
    _remove_downloads(keep=name)
    try:
        if dest.is_file() and sha256(dest) == want:
            return dest, want
        net.download(url, dest, progress, timeout=60, limit=SETUP_LIMIT)
        got = sha256(dest)
    except net.NetError as e:
        raise UpdateError(f"The download failed ({e}).") from None
    except OSError as e:
        raise UpdateError(f"Couldn't save the download ({e}).") from None
    if got != want:
        dest.unlink(missing_ok=True)
        raise UpdateError(f"The download doesn't match the release's {SUMS}, so it was "
                          f"deleted and won't be run. Try again later.")
    return dest, want


def prune() -> None:
    """Remove downloaded installers (nothing newer is out, or it's installed)."""
    _remove_downloads()


def install_argv(path) -> list[str]:
    """The silent update: the Setup with no window or question, and its log
    (INSTALL_LOG, kept when the download goes) to look at if it went wrong.
    An AppImage: put in the old one's place, once this process has gone."""
    app = appimage.image()
    if app is not None:
        return appimage.replace_argv(path, app, f'nexus{platform.SUFFIX}-agent.service')
    return [str(path), *SILENT, f'/LOG={INSTALL_LOG}']


def _clip(s, n: int) -> str:
    s = ' '.join(s.split()) if isinstance(s, str) else ''
    return s if len(s) <= n else s[:n - 1].rstrip() + '…'


def whats_new(version: str = __version__) -> list[dict]:
    """The "What's new" cards bundled for `version` ([] when none), at most
    NOTES_MAX: {'text', 'title', 'icon', 'kind'}, plain and short. An entry
    is a plain line (0.4.1) or {"text", "title", "icon", "kind", "platform"}:
    icon a name in nexus.icons, kind new|improved|fixed, platform linux|
    windows (has('proton'), never sys.platform); anything unknown is dropped."""
    try:
        notes = json.loads(NOTES.read_text(encoding='utf-8')).get(version)
    except (OSError, ValueError, AttributeError):
        return []
    here = 'linux' if has('proton') else 'windows'
    out = []
    for n in notes if isinstance(notes, list) else []:
        n = {'text': n} if isinstance(n, str) else n if isinstance(n, dict) else {}
        if n.get('platform', here) != here:
            continue
        text = _clip(n.get('text'), NOTE_LEN)
        if text:
            out.append({'text': text, 'title': _clip(n.get('title'), TITLE_LEN),
                        'icon': n['icon'] if n.get('icon') in ICONS else None,
                        'kind': n['kind'] if n.get('kind') in KINDS else None})
    return out[:NOTES_MAX]


def release_url(version: str = __version__) -> str:
    return f'https://github.com/{REPO}/releases/tag/v{version}'


def show_whats_new(last_seen: str | None, current: str, used_before: bool) -> bool:
    """Whether this start is the first one of a newer version. last_seen is
    None for people who updated from a build before this existed
    (used_before: they have a library.json) and for fresh installs (no)."""
    if last_seen is None:
        return used_before
    seen, cur = parse(last_seen), parse(current)
    return bool(seen and cur and cur > seen)


# ---- updating a git clone (Linux, w-168) ----
#
# docs/LINUX.md installs Nexus as a git clone of the public repo: the release
# copy sits at a release tag (a detached HEAD), a few people follow main.
# Such a copy, with a clean tree, updates in place: `git fetch --tags`, the
# new release's PyQt6/Python floors checked against its pyproject.toml, then
# a checkout of the tag (or a fast-forward of main). The switch itself runs
# in `nexus-cli --update-apply` (nexus/cli/selfupdate.py), a process of its
# own, after the window has gone: the source must not change under a running
# Python. Everything else (a tarball, local changes, another branch or fork,
# the dev profile) keeps the release link with a one-line reason.

ROOT = Path(__file__).resolve().parent.parent    # the checkout this Nexus runs from
DEFAULT_REMOTES = (f'https://github.com/{REPO}', f'git@github.com:{REPO}',
                   f'ssh://git@github.com/{REPO}')
REMOTES = DEFAULT_REMOTES       # origin must be one of these (tests: a temp bare repo)
FETCH_TIMEOUT = 60
STATE = DATA_DIR / 'update-git.json'   # the last switch: previous, current, outcome
GIT_LOG = CACHE_DIR / 'update-git.log'  # what --update-apply and the new window printed
_VERSION_RE = re.compile(r'^__version__\s*=\s*[\'"]([^\'"]+)[\'"]', re.M)


def _git(root, *args, timeout: float = 30) -> subprocess.CompletedProcess | None:
    """git in `root`, never asking for a password; None when git can't run."""
    if not shutil.which('git'):
        return None
    try:
        return subprocess.run(['git', '-C', str(root), *args], capture_output=True, text=True,
                              timeout=timeout, env={**os.environ, 'GIT_TERMINAL_PROMPT': '0'})
    except (OSError, subprocess.TimeoutExpired):
        return None


def _out(root, *args, **kw) -> str | None:
    """A git command's output, stripped; None when it failed."""
    r = _git(root, *args, **kw)
    return r.stdout.strip() if r is not None and r.returncode == 0 else None


def _norm_remote(url: str) -> str:
    return url.strip().rstrip('/').removesuffix('.git').rstrip('/').lower()


def _our_remote(url: str, remotes=None) -> bool:
    """Whether `url` is the public repo, in its https or ssh form."""
    return _norm_remote(url) in {_norm_remote(r) for r in (remotes or REMOTES)}


def _version_in(text: str | None) -> str:
    m = _VERSION_RE.search(text or '')
    return m.group(1) if m else ''


def _no(reason: str) -> dict:
    return {'ok': False, 'reason': reason}


def git_copy(root=None) -> dict:
    """Whether this copy can update itself from git: {ok, reason, mode, ref,
    sha, version}. mode 'tag' (a detached HEAD at a v* tag, the release
    copy) or 'main' (on main, nothing local beyond origin/main). Not ok:
    'reason' says why, one sentence for people."""
    if appimage.image():                        # and not in_app()
        return _no("Nexus can't write to the folder its AppImage is in.")
    root = Path(root or ROOT)
    if platform.PROFILE == 'dev':
        return _no("This is the dev copy (NEXUS_PROFILE=dev): update it with git yourself.")
    if not shutil.which('git'):
        return _no("git isn't installed, so this copy can't update itself.")
    top = _out(root, 'rev-parse', '--show-toplevel')
    try:
        same = top is not None and Path(top).resolve() == root.resolve()
    except OSError:
        same = False
    if not same:
        return _no("This copy isn't a git clone of Nexus.")
    origin = _out(root, 'remote', 'get-url', 'origin')
    if not origin or not _our_remote(origin):
        return _no("Its origin isn't the nexus-launcher repo.")
    # Tracked changes only: an untracked venv or stray file doesn't block an
    # update (a checkout that would overwrite one refuses, and nothing changes).
    if _out(root, 'status', '--porcelain', '--untracked-files=no') != '':
        return _no("This copy has local changes.")
    sha = _out(root, 'rev-parse', 'HEAD')
    branch = _out(root, 'symbolic-ref', '-q', '--short', 'HEAD')
    if branch == 'main':
        if not _out(root, 'rev-parse', '--verify', '--quiet', 'refs/remotes/origin/main'):
            return _no("It has no origin/main to compare main with (run git fetch once).")
        ahead = _out(root, 'rev-list', '--count', 'origin/main..HEAD')
        if ahead != '0':
            return _no("It has commits that are not on origin/main.")
        mode, ref = 'main', 'main'
    elif branch:
        return _no(f"It's on branch {branch}, not main or a release tag.")
    else:
        ref = _out(root, 'describe', '--tags', '--exact-match', '--match', 'v[0-9]*', 'HEAD')
        if not ref:
            return _no("It isn't at a release tag.")
        mode = 'tag'
    try:
        version = _version_in((root / 'nexus' / '__init__.py').read_text(encoding='utf-8'))
    except OSError:
        version = ''
    return {'ok': bool(sha), 'reason': '' if sha else "git can't read this copy.",
            'mode': mode, 'ref': ref, 'sha': sha or '', 'version': version}


def version_at(root, sha: str) -> str:
    """The __version__ of nexus/__init__.py at commit `sha` ('' if unknown)."""
    return _version_in(_out(root, 'show', f'{sha}:nexus/__init__.py'))


def describe(root, sha: str) -> dict:
    """{sha, ref, version} of a commit that is in the clone: ref is its v*
    tag, else 'main'. Raises UpdateError when the clone doesn't have it."""
    full = _out(root, 'rev-parse', '--verify', '--quiet', f'{sha}^{{commit}}')
    if not full:
        raise UpdateError(f"This copy doesn't have commit {sha[:12]}.")
    ref = _out(root, 'describe', '--tags', '--exact-match', '--match', 'v[0-9]*', full) or 'main'
    return {'sha': full, 'ref': ref, 'version': version_at(root, full)}


def git_target(copy: dict, rel: dict, root=None) -> dict:
    """What an update of this clone (git_copy()) to release `rel` switches to,
    after a `git fetch --tags origin`: {sha, ref, version}. A tag copy goes
    to the tag v<version>, a main copy to origin/main. Changes nothing in
    the tree. Raises UpdateError."""
    root = Path(root or ROOT)
    r = _git(root, 'fetch', '--quiet', '--tags', 'origin', timeout=FETCH_TIMEOUT)
    if r is None or r.returncode != 0:
        why = ((r.stderr if r is not None else '') or '').strip().splitlines()
        raise UpdateError("Couldn't get the release from GitHub"
                          + (f" ({why[-1]})." if why else "."))
    if copy.get('mode') == 'main':
        sha = _out(root, 'rev-parse', '--verify', '--quiet', 'origin/main^{commit}')
        if not sha:
            raise UpdateError("origin/main isn't there after the fetch.")
        return {'sha': sha, 'ref': 'main', 'version': version_at(root, sha)}
    tag = f"v{rel['version']}"
    sha = _out(root, 'rev-parse', '--verify', '--quiet', f'refs/tags/{tag}^{{commit}}')
    if not sha:
        raise UpdateError(f"The release tag {tag} isn't in the repo yet. Try again later.")
    return {'sha': sha, 'ref': tag, 'version': version_at(root, sha)}


def _installed_pyqt() -> str | None:
    """The PyQt6 this Python has (its version), None when it has none."""
    from importlib import metadata
    try:
        return metadata.version('PyQt6')
    except metadata.PackageNotFoundError:
        return None


def _floor(spec: str) -> tuple[int, ...]:
    m = re.search(r'>=\s*([0-9][0-9.]*)', spec or '')
    return parse(m.group(1).rstrip('.')) if m else ()


# The PyQt6 requirement itself, not PyQt6-Qt6 / PyQt6-sip.
_PYQT6 = re.compile(r'PyQt6\s*(?:[<>=!~\[;(]|$)', re.I)


def floors_unmet(root, sha: str) -> str:
    """Why the commit `sha` can't run here: the Python and PyQt6 floors in
    its pyproject.toml (read from git, before anything is checked out)
    against this Python and its PyQt6. '' when both are met."""
    try:
        meta = tomllib.loads(_out(root, 'show', f'{sha}:pyproject.toml') or '').get('project', {})
    except ValueError:
        meta = {}
    version = version_at(root, sha) or 'the new version'
    py = _floor(meta.get('requires-python', ''))
    if py and tuple(sys.version_info[:len(py)]) < py:
        return (f"Nexus {version} needs Python {'.'.join(map(str, py))} or newer "
                f"(this is {sys.version.split()[0]}). Nothing was changed.")
    for dep in meta.get('dependencies') or []:
        if isinstance(dep, str) and _PYQT6.match(dep) and (want := _floor(dep)):
            have = _installed_pyqt()
            if not have:
                return (f"Nexus {version} needs PyQt6 {'.'.join(map(str, want))} or newer, "
                        f"and this Python has none. Nothing was changed.")
            if parse(re.match(r'[0-9.]*', have).group().rstrip('.'))[:len(want)] < want:
                return (f"Nexus {version} needs PyQt6 {'.'.join(map(str, want))} or newer "
                        f"(this has {have}). Update PyQt6 first; nothing was changed.")
    return ''


def _last_line(text: str | None) -> str:
    lines = [ln.strip() for ln in (text or '').splitlines() if ln.strip()]
    return lines[-1] if lines else ''


def switch_to(root, sha: str) -> None:
    """Put the clone at commit `sha`: a detached HEAD checks it out (the
    release copy, at a tag); on main a newer commit is a fast-forward and an
    older one (going back) a `reset --keep`, so main stays main. Raises
    UpdateError, leaving the tree as git left it (it refuses rather than
    half-switch)."""
    root = Path(root)
    full = _out(root, 'rev-parse', '--verify', '--quiet', f'{sha}^{{commit}}')
    if not full:
        raise UpdateError(f"This copy doesn't have commit {sha[:12]}.")
    if _out(root, 'symbolic-ref', '-q', '--short', 'HEAD') == 'main':
        ahead = _git(root, 'merge-base', '--is-ancestor', 'HEAD', full)
        forward = ahead is not None and ahead.returncode == 0
        args = (('merge', '--ff-only', '--quiet', full) if forward
                else ('reset', '--quiet', '--keep', full))
    else:
        args = ('checkout', '--quiet', '--detach', full)
    r = _git(root, *args, timeout=120)
    if r is None or r.returncode != 0:
        why = _last_line(r.stderr if r is not None else '')
        raise UpdateError(f"git {args[0]} failed" + (f": {why}" if why else "."))


PROBE = ('import sys; sys.path.insert(0, sys.argv[1]); '
         'import nexus, nexus.cli, nexus.gui.window; print(nexus.__version__)')


def probe(root, python: str, version: str | None = None) -> tuple[bool, str]:
    """Can the copy in `root` start? Imports nexus, nexus.cli and the window
    module with `python` in a process of its own: (True, its version) or
    (False, why). With `version`, the copy must say that version."""
    try:
        r = subprocess.run([python, '-c', PROBE, str(root)], cwd=str(root), capture_output=True,
                           text=True, timeout=60,
                           env={**os.environ, 'PYTHONDONTWRITEBYTECODE': '1'})
    except (OSError, subprocess.TimeoutExpired) as e:
        return False, f"it couldn't be started ({e})"
    if r.returncode != 0:
        return False, _last_line(r.stderr) or f"it exited with {r.returncode}"
    got = _last_line(r.stdout)
    if version and got != version:
        return False, f"it says it is {got or 'no version'}, not {version}"
    return True, got


# The last switch (STATE): {previous, current: {sha, ref, version}, outcome,
# message, shown, at, back}. outcome: 'switching' (under way; one older than
# STALE died part-way and reads as 'failed'), 'updated', 'went-back',
# 'rolled-back' (the new one didn't start; back on previous) or 'failed'
# (nothing changed). The next window start toasts it once. 'back' is the
# last successful update ({from, to}); it outlives the switches after it
# (an abort, a roll-back) so Go back stays until it's used.
OUTCOMES = ('updated', 'went-back', 'rolled-back', 'failed')
STALE = 300
_KEEP = object()


def read_state() -> dict:
    try:
        st = json.loads(STATE.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}
    if not isinstance(st, dict):
        return {}
    at = st.get('at')
    if st.get('outcome') == 'switching' and \
            (not isinstance(at, (int, float)) or time.time() - at > STALE):
        st = {**st, 'outcome': 'failed',
              'message': "An update stopped part-way. Check the copy with git status."}
    return st


def _write_state(st: dict) -> None:
    try:
        STATE.parent.mkdir(parents=True, exist_ok=True)
        tmp = STATE.with_name(STATE.name + '.tmp')
        tmp.write_text(json.dumps(st, indent=1), encoding='utf-8')
        os.replace(tmp, STATE)
    except OSError:
        pass


def save_state(previous: dict, current: dict, outcome: str, message: str = '',
               back=_KEEP) -> None:
    """A switch from `previous` to `current`. 'updated' makes it the one Go
    back undoes, 'went-back' clears that; otherwise `back` is kept (or set,
    to restore what it was before a switch that was undone)."""
    if back is _KEEP:
        back = read_state().get('back')
        if outcome == 'updated':
            back = {'from': previous, 'to': current}
        elif outcome == 'went-back':
            back = None
    _write_state({'previous': previous, 'current': current, 'outcome': outcome,
                  'message': message, 'shown': False, 'at': time.time(), 'back': back})


def record_outcome(outcome: str, message: str = '') -> None:
    """An abort that changed nothing: only the outcome and why; the last
    switch (and Go back) stay as they were."""
    _write_state({**read_state(), 'outcome': outcome, 'message': message, 'shown': False,
                  'at': time.time()})


def go_back_offer(running: str = __version__) -> dict | None:
    """The copy to go back to ({sha, ref, version}) after an update to the
    version that runs now; None otherwise (and while a switch is under way)."""
    st = read_state()
    back = st.get('back')
    if st.get('outcome') == 'switching' or not isinstance(back, dict):
        return None
    frm, to = back.get('from'), back.get('to')
    if not isinstance(frm, dict) or not isinstance(to, dict):
        return None
    return frm if frm.get('sha') and to.get('version') == running else None


def git_info(rel: dict | None) -> dict:
    """The update check's git_copy() answer on Linux ({} elsewhere, or when
    it wasn't asked)."""
    g = (rel or {}).get('git') if has('git_update') else None
    return g if isinstance(g, dict) else {}


def take_outcome() -> dict | None:
    """The last switch's state, once (the window's start toast), else None."""
    st = read_state()
    if st.get('outcome') not in OUTCOMES or st.get('shown'):
        return None
    _write_state({**st, 'shown': True})
    return st
