"""Steam: non-Steam-game shortcuts, accounts, compat-tool mappings."""

import os
import re
import shlex
import shutil
import subprocess
import sys
import zlib
from datetime import datetime
from pathlib import Path

from nexus import configfile, features, platform

from .common import (atomic_write, backup_file, log, make_slug, STEAM_CONFIG_VDF,
    STEAM_ROOT, VDF_ERRORS)


def shortcut_appid(exe: str, appname: str) -> int:
    """Steam's non-Steam appid: unsigned 32-bit (high bit set)."""
    crc = zlib.crc32(f'"{exe}"{appname}'.encode('utf-8')) & 0xffffffff
    return crc | 0x80000000


def _stored_appid(slug: str) -> int | None:
    """The appid already recorded for this game in games.json, if it is a valid
    non-Steam shortcut id (unsigned 32-bit with the high bit set)."""
    try:
        val = int((registry_get(slug) or {}).get('steam_appid') or 0)
    except (TypeError, ValueError):
        return None
    return val if 0x80000000 <= val <= 0xFFFFFFFF else None


def _appid_signed(unsigned: int) -> int:
    """shortcuts.vdf stores appid as a signed int32."""
    return unsigned - 0x100000000 if unsigned >= 0x80000000 else unsigned


def steam_is_running() -> bool:
    """The client or its web helper (comm is cut at 15 characters, so the
    helper is matched by its start)."""
    return any(n == 'steam' or n.startswith('steamwebhelper')
               for n in (p.name.lower() for p in platform.processes()))


def _load_vdf_text(path: Path) -> dict:
    """Parse a text-mode .vdf. Returns {} on any failure (missing lib/file)."""
    from nexus import steamlib
    return steamlib._load_vdf(path)


def _steam_login_users() -> dict[int, dict]:
    """config/loginusers.vdf keyed by Steam3 accountid. Carries AccountName,
    PersonaName, AutoLogin and the last-login Timestamp for each account."""
    users = _load_vdf_text(STEAM_ROOT / 'config' / 'loginusers.vdf').get('users', {})
    out: dict[int, dict] = {}
    for steamid64, entry in users.items():
        if not isinstance(entry, dict):
            continue
        try:
            accountid = int(steamid64) & 0xFFFFFFFF
        except (TypeError, ValueError):
            continue
        try:
            ts = int(entry.get('Timestamp', 0))
        except (TypeError, ValueError):
            ts = 0
        out[accountid] = {
            'steamid64': str(steamid64),
            'account_name': entry.get('AccountName', ''),
            'persona': entry.get('PersonaName', ''),
            'autologin': entry.get('AutoLogin') == '1',
            # Steam sets MostRecent on the account it last signed in as.
            'most_recent': entry.get('MostRecent') == '1',
            'timestamp': ts,
        }
    return out


def _steam_last_logged_in() -> int | None:
    """The accountid Steam most recently *signed in as*, from its connection
    log. This is the only signal that survives a manual account switch --
    loginusers' AutoLogin flag keeps pointing at the auto-login account even
    after you switch away from it."""
    path = STEAM_ROOT / 'logs' / 'connection_log.txt'
    try:
        with open(path, 'rb') as f:
            # Tail only; this log grows without bound.
            f.seek(0, os.SEEK_END)
            f.seek(max(0, f.tell() - 256 * 1024))
            tail = f.read().decode('utf-8', errors='replace')
    except OSError:
        return None
    hit = None
    for m in re.finditer(r'\[Logged On,[^\]]*\]\s*\[U:1:(\d+)\]', tail):
        hit = m.group(1)
    try:
        return int(hit) if hit else None
    except ValueError:
        return None


def _count_shortcuts(path: Path) -> int:
    """How many non-Steam shortcuts a profile actually holds. An emptied
    shortcuts.vdf still exists on disk, so presence of the file says nothing."""
    try:
        import vdf
        with open(path, 'rb') as f:
            return len(vdf.binary_load(f).get('shortcuts', {}))
    except VDF_ERRORS:
        return 0


def steam_accounts() -> list[dict]:
    """Every Steam userdata profile on disk, newest-login first. Each dict has
    accountid/account_name/persona/autologin/logged_in plus whether the profile
    already holds shortcuts."""
    base = STEAM_ROOT / 'userdata'
    if not base.is_dir():
        return []
    logins = _steam_login_users()
    last = _steam_last_logged_in()
    out = []
    for d in base.iterdir():
        # '0' is Steam's anonymous/offline stub, never a real account.
        if not d.is_dir() or d.name == '0':
            continue
        try:
            accountid = int(d.name)
        except ValueError:
            continue
        cfg = d / 'config'
        if not cfg.is_dir():
            continue
        info = dict(logins.get(accountid, {}))
        localconfig = cfg / 'localconfig.vdf'
        try:
            mtime = localconfig.stat().st_mtime
        except OSError:
            mtime = 0.0
        info.update({
            'accountid': accountid,
            'config_dir': cfg,
            'shortcut_count': _count_shortcuts(cfg / 'shortcuts.vdf'),
            'has_localconfig': localconfig.exists(),
            'mtime': mtime,
            'logged_in': accountid == last,
        })
        info.setdefault('account_name', '')
        info.setdefault('persona', '')
        info.setdefault('autologin', False)
        info.setdefault('timestamp', 0)
        out.append(info)
    out.sort(key=lambda a: (a['timestamp'], a['mtime']), reverse=True)
    return out


def match_steam_account(want: str, accounts: list[dict]) -> dict | None:
    """Resolve a user-supplied account selector against `accounts`. Accepts a
    Steam3 accountid, a steamid64, a login name or a persona name (the last two
    case-insensitively)."""
    want = str(want).strip()
    if not want:
        return None
    for a in accounts:
        if want == str(a['accountid']) or want == a.get('steamid64'):
            return a
    low = want.lower()
    for key in ('account_name', 'persona'):
        for a in accounts:
            if (a.get(key) or '').lower() == low:
                return a
    return None


# Set once in main() from --steam-account or config [integrations] steam_account.
STEAM_ACCOUNT_PIN: str | None = None


def set_steam_account_pin(pin) -> None:
    """Which Steam account gets the shortcuts (--steam-account / config)."""
    global STEAM_ACCOUNT_PIN
    STEAM_ACCOUNT_PIN = pin


_STEAM_PROFILE: tuple[Path | None, str, str] | None = None
_STEAM_ANNOUNCED = False


def resolve_steam_account() -> tuple[dict | None, str]:
    """Pick the Steam account to write shortcuts/artwork into, and say why.

    Precedence, most to least authoritative:
      1. an explicit pin (--steam-account / config [integrations] steam_account)
      2. the account Steam last signed in as (connection log)
      3. loginusers MostRecent, then AutoLogin=1
      4. the most recent loginusers Timestamp
      5. the profile whose localconfig.vdf was touched most recently

    Never falls back to sorting by directory name: with two profiles that both
    look "used", a name sort silently picks whichever id happens to be larger.
    """
    accounts = steam_accounts()
    if not accounts:
        return None, 'no userdata profile on disk'

    # config again: only the CLI's main() sets the pin, the window's process doesn't
    pin = STEAM_ACCOUNT_PIN or configfile.load()['steam_account']
    if pin:
        hit = match_steam_account(pin, accounts)
        if hit:
            return hit, f'pinned to {pin!r}'
        known = ', '.join(steam_account_label(a) for a in accounts) or 'none'
        print(f"  [!] Steam: pinned account {pin!r} not found "
              f"(have: {known}) — falling back to auto-detect.", file=sys.stderr)

    for a in accounts:
        if a.get('logged_in'):
            return a, 'last signed in to Steam'
    for a in accounts:
        if a.get('most_recent'):
            return a, 'most recent in loginusers.vdf'
    for a in accounts:
        if a.get('autologin'):
            return a, 'Steam auto-login account'
    dated = [a for a in accounts if a.get('timestamp')]
    if dated:
        return dated[0], 'newest login timestamp'
    return max(accounts, key=lambda a: a['mtime']), 'most recently used profile'


def steam_account_label(account: dict) -> str:
    """'12345678 (mylogin / My Persona)' — for logs and --doctor."""
    names = [n for n in (account.get('account_name'), account.get('persona')) if n]
    seen, uniq = set(), []
    for n in names:
        if n.lower() not in seen:
            seen.add(n.lower())
            uniq.append(n)
    suffix = f" ({' / '.join(uniq)})" if uniq else ''
    return f"{account['accountid']}{suffix}"


def find_steam_userdata(announce: bool = False) -> Path | None:
    """The userdata/<id>/config dir shortcuts and grid art belong in. Decided
    once per run by resolve_steam_account().

    Pass announce=True from paths that *write* to Steam, so a wrong account is
    visible instead of silent. Read-only callers stay quiet -- `--list --json`
    parses stdout, so a stray line there breaks the GUI."""
    global _STEAM_PROFILE, _STEAM_ANNOUNCED
    if _STEAM_PROFILE is None:
        account, why = resolve_steam_account()
        _STEAM_PROFILE = ((account['config_dir'] if account else None), why,
                          (steam_account_label(account) if account else ''))
    cfg_dir, why, label = _STEAM_PROFILE
    if announce and cfg_dir and not _STEAM_ANNOUNCED:
        _STEAM_ANNOUNCED = True
        log.print(f"  Steam account: {label} — {why}.")
    return cfg_dir


def _wait_for_steam_closed() -> bool:
    """If Steam is running, prompt to close it. Returns True if OK to write."""
    if not steam_is_running():
        return True
    log.print("\n  [!] Steam is running. It rewrites shortcuts.vdf on exit, so a")
    log.print("      shortcut written now would be lost. Fully quit Steam first.")
    while True:
        try:
            ans = input("  [Enter] once Steam is closed, or 's' to skip Steam: ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            return False
        if ans == 's':
            return False
        if not steam_is_running():
            return True
        log.print("  Steam still appears to be running...")


def _copy_grid_art(grid_dir: Path, unsigned_appid: int, artwork: dict) -> None:
    """Copy fetched artwork into Steam's grid/ dir using appid-based names."""
    grid_dir.mkdir(parents=True, exist_ok=True)
    mapping = {
        'cover': f"{unsigned_appid}p",       # vertical capsule
        'hero':  f"{unsigned_appid}_hero",
        'logo':  f"{unsigned_appid}_logo",
        'icon':  f"{unsigned_appid}_icon",
    }
    for kind, stem in mapping.items():
        src = artwork.get(kind)
        if not src:
            continue
        ext = src.suffix or '.png'
        try:
            shutil.copyfile(src, grid_dir / f"{stem}{ext}")
        except OSError:
            pass


def _ci_key(node, key: str):
    """Case-insensitive dict key lookup (Steam's VDF casing varies)."""
    if not isinstance(node, dict):
        return None
    for k in node:
        if k.lower() == key.lower():
            return k
    return None


def _write_compat_mapping(unsigned_appid: int, proton_name: str | None) -> bool:
    """Set (proton_name given) or clear (None) the Steam Play compat tool for a
    non-Steam appid in config.vdf. Steam must be closed (it rewrites config.vdf
    on exit). Best-effort, never raises."""
    try:
        import vdf
    except ImportError:
        return False
    if not STEAM_CONFIG_VDF.exists():
        return False
    try:
        with open(STEAM_CONFIG_VDF, encoding='utf-8', errors='replace') as f:
            data = vdf.load(f)
    except VDF_ERRORS:
        return False
    node = data
    for key in ('InstallConfigStore', 'Software', 'Valve', 'Steam'):
        k = _ci_key(node, key)
        if k is None:
            if proton_name is None:
                return False
            node[key] = {}          # build the path when forcing a tool
            k = key
        node = node[k]
    mk = _ci_key(node, 'CompatToolMapping')
    if mk is None:
        if proton_name is None:
            return False
        node['CompatToolMapping'] = {}
        mk = 'CompatToolMapping'
    mapping = node[mk]
    aid = str(unsigned_appid)
    if proton_name is None and aid not in mapping:
        return False  # nothing to clear
    if proton_name is None:
        del mapping[aid]
    else:
        cur = mapping.get(aid)
        if isinstance(cur, dict) and cur.get('name') == proton_name:
            return True     # already set — don't churn config.vdf + a backup
        mapping[aid] = {"name": proton_name, "config": "", "priority": "250"}
    try:
        payload = vdf.dumps(data, pretty=True)
        backup_file(STEAM_CONFIG_VDF)
        atomic_write(STEAM_CONFIG_VDF, payload)
    except (OSError, ValueError):
        return False
    return True


def set_steam_compat_tool(unsigned_appid: int, proton_name: str) -> bool:
    """Force a Steam Play compat tool for a non-Steam appid (native mode: Steam
    runs the game .exe through this Proton)."""
    return _write_compat_mapping(unsigned_appid, proton_name)


def _read_compat_mapping() -> dict[str, str]:
    """Read-only: {appid_str: proton_name} from Steam's CompatToolMapping in
    config.vdf. Never writes; returns {} on any failure."""
    try:
        import vdf
    except ImportError:
        return {}
    if not STEAM_CONFIG_VDF.exists():
        return {}
    try:
        with open(STEAM_CONFIG_VDF, encoding='utf-8', errors='replace') as f:
            data = vdf.load(f)
    except VDF_ERRORS:
        return {}
    node = data
    for key in ('InstallConfigStore', 'Software', 'Valve', 'Steam'):
        k = _ci_key(node, key)
        if k is None:
            return {}
        node = node[k]
    mk = _ci_key(node, 'CompatToolMapping')
    if mk is None:
        return {}
    mapping = node[mk]
    return {aid: e.get('name', '') for aid, e in mapping.items() if isinstance(e, dict)}


# ---------------------------------------------------------------------------
# One LaunchOptions value in localconfig.vdf (w-239)
# ---------------------------------------------------------------------------
#
# A per-account file of megabytes (play time, cloud state, friends) that
# Steam owns. Nexus changes one value in it, as a text splice: the rest of
# the file stays byte for byte, and python-vdf only checks the result (both
# files parse, and the parses differ in that value alone).

class LocalConfigError(ValueError):
    """localconfig.vdf can't be read or changed safely; the text says why."""


_VDF_TOKEN_RE = re.compile(r'"(?:[^"\\]|\\.)*"|[{}]|//[^\n]*|\s+')
_APPS_PATH = ('userlocalconfigstore', 'software', 'valve', 'steam', 'apps')
_VDF_UNESCAPE = {'n': '\n', 't': '\t', 'v': '\v', 'b': '\b', 'r': '\r', 'f': '\f',
                 'a': '\a', '\\': '\\', '?': '?', '"': '"', "'": "'"}


def _vdf_tokens(text: str) -> list[tuple[str, int, int]]:
    """(kind, start, end) for each quoted string ('str'), '{' and '}', with
    whitespace and // comments skipped. Anything else (an unquoted word, a
    stray quote) raises: then Nexus doesn't know the file well enough."""
    out, pos = [], 0
    while pos < len(text):
        m = _VDF_TOKEN_RE.match(text, pos)
        if not m:
            raise LocalConfigError(f"unexpected text at offset {pos}")
        tok = m.group()
        if tok.startswith('"'):
            out.append(('str', m.start(), m.end()))
        elif tok in '{}':
            out.append((tok, m.start(), m.end()))
        pos = m.end()
    return out


def _vdf_escape(s: str) -> str:
    """Text as it is stored inside a VDF string (Steam's escapes)."""
    return (s.replace('\\', '\\\\').replace('"', '\\"').replace('\n', '\\n')
            .replace('\t', '\\t').replace('\r', '\\r'))


def _vdf_unescape(s: str) -> str:
    """A stored VDF string's text (python-vdf's rules)."""
    return re.sub(r'\\(.)', lambda m: _VDF_UNESCAPE.get(m.group(1), m.group()), s or '')


def localconfig_path(account) -> Path:
    """userdata/<accountid>/config/localconfig.vdf for an account id or dict."""
    aid = account.get('accountid') if isinstance(account, dict) else account
    return STEAM_ROOT / 'userdata' / str(aid) / 'config' / 'localconfig.vdf'


def _locate_launch_options(text: str, appid) -> dict:
    """Where apps/<appid> and its LaunchOptions value sit in the text:
    {block: (open, close) | None, key: (start, end) | None,
     value: (start, end) of the raw value inside its quotes | None}."""
    want = (*_APPS_PATH, str(appid))
    stack: list[str] = []
    key = None
    found = {'block': None, 'key': None, 'value': None}
    open_at = None
    for kind, s, e in _vdf_tokens(text):
        if kind == 'str':
            if key is None:
                key = (s, e)
                continue
            ks, ke = key
            key = None
            if (tuple(stack) == want
                    and _vdf_unescape(text[ks + 1:ke - 1]).lower() == 'launchoptions'):
                if found['key'] is not None:
                    raise LocalConfigError(f"LaunchOptions appears twice for app {appid}")
                found['key'], found['value'] = (ks, ke), (s + 1, e - 1)
        elif kind == '{':
            if key is None:
                raise LocalConfigError(f"a block without a name at offset {s}")
            stack.append(_vdf_unescape(text[key[0] + 1:key[1] - 1]).lower())
            key = None
            if tuple(stack) == want:
                if found['block'] is not None:
                    raise LocalConfigError(f"app {appid} appears twice")
                open_at = s
        else:
            if key is not None or not stack:
                raise LocalConfigError(f"unexpected }} at offset {s}")
            if tuple(stack) == want:
                found['block'] = (open_at, s)
            stack.pop()
    if stack or key is not None:
        raise LocalConfigError("the file ends inside a block")
    return found


def _read_localconfig(path: Path) -> str:
    try:
        # surrogateescape: any byte that isn't UTF-8 goes back out unchanged.
        return path.read_bytes().decode('utf-8', 'surrogateescape')
    except OSError as e:
        raise LocalConfigError(f"can't read {path.name} ({e.strerror or e})") from None


def launch_options_raw(path: Path, appid) -> tuple[str | None, tuple | None, bool]:
    """(raw value still VDF-escaped or None, its (start, end) in the text or
    None, whether apps/<appid> exists). Keys match case-insensitively.
    Read-only; raises LocalConfigError when the file can't be read or isn't
    laid out as Steam writes it."""
    text = _read_localconfig(path)
    at = _locate_launch_options(text, appid)
    if at['value'] is None:
        return None, None, at['block'] is not None
    s, e = at['value']
    return text[s:e], (s, e), True


def launch_options_containing(path: Path, needle: str) -> dict[str, str]:
    """{appid: raw LaunchOptions} for every app whose (VDF-escaped) value
    holds `needle`, without python-vdf: a missing file, or one without the
    needle anywhere, costs a read only. Read-only; LocalConfigError when the
    file can't be read or isn't laid out as Steam writes it (w-241)."""
    text = _read_localconfig(path)
    if needle not in text:
        return {}
    out: dict[str, str] = {}
    stack: list[str] = []
    key = None
    for kind, s, e in _vdf_tokens(text):
        if kind == 'str':
            if key is None:
                key = (s, e)
                continue
            ks, ke = key
            key = None
            if (len(stack) == len(_APPS_PATH) + 1 and tuple(stack[:-1]) == _APPS_PATH
                    and _vdf_unescape(text[ks + 1:ke - 1]).lower() == 'launchoptions'
                    and needle in text[s + 1:e - 1]):
                out[stack[-1]] = text[s + 1:e - 1]
        elif kind == '{':
            if key is None:
                raise LocalConfigError(f"a block without a name at offset {s}")
            stack.append(_vdf_unescape(text[key[0] + 1:key[1] - 1]).lower())
            key = None
        else:
            if key is not None or not stack:
                raise LocalConfigError(f"unexpected }} at offset {s}")
            stack.pop()
    return out


def _vdf_parse(text: str, what: str) -> dict:
    try:
        import vdf
        return vdf.loads(text)
    except VDF_ERRORS as e:
        raise LocalConfigError(f"{what} doesn't parse ({e})") from None


def _app_node(data: dict, appid):
    node = data
    for key in (*_APPS_PATH, str(appid)):
        k = _ci_key(node, key)
        if k is None:
            return None
        node = node[k]
    return node if isinstance(node, dict) else None


def _newline(text: str, at: int) -> str:
    return '\r\n' if text[max(0, at - 2):at] == '\r\n' else '\n'


def set_launch_options_raw(path: Path, appid, expect_raw: str | None,
                           new_raw: str | None) -> bool:
    """Replace apps/<appid>/LaunchOptions in localconfig.vdf with `new_raw`
    (VDF-escaped text; None removes the key line). Re-reads the file and
    refuses when the value isn't `expect_raw` (None: no key) any more. Only
    that value changes; everything else stays byte for byte. A file that
    doesn't parse is never written, and the new text must parse to the old
    data with that one value changed. Backs the file up first. True when
    written, False when it already held `new_raw`; LocalConfigError says why
    it refused. Steam must be closed (the caller checks)."""
    if new_raw is not None and not re.fullmatch(r'(?:[^"\\\n\r]|\\.)*', new_raw):
        raise LocalConfigError("the new launch options aren't VDF-escaped text")
    text = _read_localconfig(path)
    at = _locate_launch_options(text, appid)
    if at['block'] is None:
        raise LocalConfigError(f"Steam has no settings for app {appid} yet")
    cur = text[at['value'][0]:at['value'][1]] if at['value'] else None
    if cur != expect_raw:
        raise LocalConfigError("its launch options changed since Nexus read them")
    if cur == new_raw:
        return False
    old = _vdf_parse(text, path.name)
    if at['value'] and new_raw is not None:
        s, e = at['value']
        new_text = text[:s] + new_raw + text[e:]
    elif new_raw is not None:                         # add the key, indented like its siblings
        close = at['block'][1]
        ls = text.rfind('\n', 0, close) + 1
        indent = text[ls:close]
        line = f'"LaunchOptions"\t\t"{new_raw}"'
        if indent.strip(' \t') or ls <= at['block'][0]:
            new_text = text[:close] + line + ' ' + text[close:]
        else:
            new_text = text[:ls] + f'{indent}\t{line}{_newline(text, ls)}' + text[ls:]
    else:                                             # drop the key line
        ks, ve = at['key'][0], at['value'][1] + 1
        ls = text.rfind('\n', 0, ks) + 1
        le = text.find('\n', ve)
        le = len(text) if le < 0 else le + 1
        if text[ls:ks].strip(' \t') or text[ve:le].strip():
            new_text = text[:ks] + text[ve:]
        else:
            new_text = text[:ls] + text[le:]
    want = old
    node = _app_node(want, appid)
    if node is None:
        raise LocalConfigError(f"python-vdf doesn't see app {appid}")
    k = _ci_key(node, 'LaunchOptions') or 'LaunchOptions'
    if new_raw is None:
        node.pop(k, None)
    else:
        node[k] = _vdf_unescape(new_raw)
    if _vdf_parse(new_text, "the changed file") != want:
        raise LocalConfigError("the change would touch more than the launch options")
    try:
        backup_file(path)
        atomic_write(path, new_text.encode('utf-8', 'surrogateescape'))
    except OSError as e:
        raise LocalConfigError(f"can't write {path.name} ({e.strerror or e})") from None
    return True


def _ensure_tracked_files(game_dir: Path) -> None:
    """Create an empty <game_dir>/tracked_files if it doesn't exist.

    Real Proton only creates this bookkeeping file via its own first-run
    copy_pfx() ('w' mode), gated on game_dir/pfx/creation_sync_guard being
    absent. umu-run's bootstrap already drops that guard file (and
    .update-timestamp) in every prefix this tool creates, so real Proton
    permanently skips copy_pfx() here and jumps straight to
    update_builtin_libs(), which unconditionally opens tracked_files for
    reading and crashes with FileNotFoundError before the game starts (seen
    live in Steam's own logs, identically, for both GE-Proton and
    proton-cachyos-slr — this is why Steam-launched shortcuts crash while
    Heroic/launch.sh, which never go through this Proton code path, don't).

    An empty file is exactly what a genuinely-fresh Proton-managed prefix
    looks like right before its own first update_builtin_libs() call, so this
    is always safe. Never touch creation_sync_guard/.update-timestamp/version/
    config_info here — synthesizing those would re-enable copy_pfx() and have
    Proton copy its own prefix skeleton over the umu-managed one. Never
    truncate an existing (non-empty) tracked_files."""
    tf = game_dir / 'tracked_files'
    try:
        if not tf.exists():
            game_dir.mkdir(parents=True, exist_ok=True)
            tf.touch()
    except OSError as e:
        log.print(f"  [!] Steam: could not create {tf} ({e}) — Proton may still crash on launch.")


def _redirect_compatdata(unsigned_appid: int, game_dir: Path) -> None:
    """Make Steam's per-game prefix dir a symlink to our install's game_dir, so
    Steam's forced Proton uses the prefix the game was installed into
    (game_dir/pfx) instead of a fresh empty one."""
    cd = STEAM_ROOT / "steamapps" / "compatdata"
    cd.mkdir(parents=True, exist_ok=True)
    link = cd / str(unsigned_appid)
    try:
        if link.is_symlink():
            if link.resolve() == game_dir.resolve():
                _ensure_tracked_files(game_dir)
                return
            link.unlink()
        elif link.is_dir():
            # A throwaway prefix Steam made earlier. It is usually empty — but
            # if the game was ever launched against it, this is where its saves
            # went, and renaming it silently would look exactly like data loss.
            saves = find_prefix_savedata(link)
            ts = datetime.now().strftime('%Y%m%d-%H%M%S')
            dest = cd / f"{unsigned_appid}.bak-{ts}"
            link.rename(dest)
            if saves:
                log.print(f"\n  [!] Steam had its own prefix at compatdata/{unsigned_appid}")
                log.print(f"      and it contains {len(saves)} file(s) that look like SAVE DATA.")
                log.print(f"      Moved to: {dest}")
                log.print(f"      Your install prefix ({game_dir}/pfx) is used from now on.")
                log.print( "      If the game has lost progress, copy the saves across:")
                # `saves` was collected before the rename, so rebase onto dest.
                sub = 'pfx/drive_c/users' if (dest / 'pfx').is_dir() else 'drive_c/users'
                log.print(f"        cp -a \"{dest}/{sub}/.\" \\")
                log.print(f"              \"{game_dir}/pfx/drive_c/users/\"")
                log.print()
        elif link.exists():
            link.unlink()
        link.symlink_to(game_dir)
        _ensure_tracked_files(game_dir)
        log.print(f"  Steam: prefix redirected to {game_dir}/pfx (compatdata symlink).")
    except OSError as e:
        log.print(f"  [!] Steam: could not redirect compatdata ({e}).")


def _shortcut_uid(entry: dict) -> int:
    """A shortcuts.vdf entry's appid as unsigned (the file stores int32)."""
    try:
        return int(entry.get('appid', 0)) & 0xFFFFFFFF
    except (TypeError, ValueError):
        return 0


def load_shortcuts(path: Path) -> dict | None:
    """Parse a binary shortcuts.vdf. A missing file is an empty library; a file
    that exists but can't be parsed returns None — callers must then leave it
    alone, because writing back an empty dict would delete every other
    non-Steam shortcut the user has."""
    try:
        import vdf
    except ImportError:
        return None
    if not path.exists():
        return {'shortcuts': {}}
    try:
        with open(path, 'rb') as f:
            data = vdf.binary_load(f)
    except VDF_ERRORS as e:
        # stderr: this also runs under --list --json, whose stdout is parsed.
        print(f"  [!] Steam: could not parse {path} ({e}) — leaving it untouched.",
              file=sys.stderr)
        return None
    if not isinstance(data.get('shortcuts'), dict):
        data['shortcuts'] = {}
    return data


def save_shortcuts(path: Path, data: dict) -> bool:
    """Back up then atomically rewrite shortcuts.vdf. Returns success."""
    import vdf
    try:
        payload = vdf.binary_dumps(data)
        backup_file(path)
        atomic_write(path, payload)
    except (OSError, ValueError, TypeError) as e:
        log.print(f"  [!] Steam: failed to write {path.name} ({e}).")
        return False
    return True


def split_game_shortcuts(shortcuts: dict, slug: str) -> tuple[list[dict], list[dict]]:
    """(others, ours): the shortcut(s) belonging to this game, and the rest.
    Matched by the appid recorded in games.json when that entry still exists
    (survives a rename inside Steam, and never catches an unrelated shortcut
    that merely has the same name); otherwise by AppName slug."""
    entries = [e for e in shortcuts.values() if isinstance(e, dict)]
    stored = _stored_appid(slug)
    ours = [e for e in entries if stored and _shortcut_uid(e) == stored]
    if not ours:
        ours = [e for e in entries if make_slug(e.get('AppName', '')) == slug]
    others = [e for e in entries if not any(e is o for o in ours)]
    return others, ours


def add_steam_shortcut_native(display_name: str, slug: str, exe: Path,
                              game_dir: Path, proton: Path,
                              artwork: dict | None,
                              launch_options: str | None = None,
                              native: bool = False, store_auth: bool = False) -> int | None:
    """Add a non-Steam shortcut that Steam runs the *native* way: the raw game
    .exe through a forced Proton, with the prefix redirected to our installed
    game_dir. This matches how Heroic runs it. On Windows (no compatdata)
    it's just the exe: no Proton, no prefix. Returns the appid or None.

    Re-adding an existing shortcut updates it in place: the user's collections,
    hidden flag, play time, custom icon and launch options are kept.
    `launch_options` (from the game's launch profile) replaces the launch
    options when given; None leaves whatever is there.

    `native`: the game is a Linux build and `exe` its start script: Steam runs
    it as itself (no forced Proton, no prefix redirect) and a Proton mapping an
    earlier shortcut for it had is cleared.

    `store_auth`: the game needs its store's sign-in at every start (Epic):
    the shortcut runs `nexus-cli --launch SLUG --from-steam`, which fetches it
    (a Linux program: no forced Proton, no prefix redirect); the launch
    profile's options are in launch.sh, so `launch_options` is not used."""
    try:
        import vdf  # noqa: F401
    except ImportError:
        log.print("  [i] Steam: python 'vdf' library not available — skipping.")
        return None
    if store_auth:
        from nexus.paths import cli_command
        # nexus-cli --launch starts the game from the exe's own folder itself
        # (sunshine._start_game cwd), so StartDir is only nexus-cli's.
        argv = cli_command()           # the whole command: from source on Windows it is python + a script
        quote = shlex.quote if features.has('compatdata') else (lambda a: subprocess.list2cmdline([a]))
        exe, native = Path(argv[0]), True
        launch_options = ' '.join([*map(quote, argv[1:]), '--launch', slug, '--from-steam'])
    compat = features.has('compatdata') and not native    # Linux: through Proton, in our prefix
    if not (exe and (proton or not compat)):
        log.print("  [i] Steam: need a game exe and a Proton for native mode — skipping.")
        return None
    cfg_dir = find_steam_userdata(announce=True)
    if not cfg_dir:
        log.print("  [i] Steam: no userdata profile found — skipping.")
        return None
    if not _wait_for_steam_closed():
        log.print("  [i] Steam: skipped (Steam running / user opted out).")
        return None

    exe_str = str(exe)
    # Reuse the appid this game already has, if any. The appid is
    # crc32(exe + display_name), so recomputing it after a rename or an
    # exe-path change produces a *different* id — which orphans the game's
    # compatdata prefix (and every save in it), its grid art and its forced
    # Proton mapping, while looking like nothing happened.
    unsigned = _stored_appid(slug) or shortcut_appid(exe_str, display_name)
    icon = str(artwork['icon']) if artwork and artwork.get('icon') else ''

    shortcuts_path = cfg_dir / 'shortcuts.vdf'
    data = load_shortcuts(shortcuts_path)
    if data is None:
        log.print("  [!] Steam: shortcut NOT added — fix or remove the damaged "
                  "shortcuts.vdf first (Steam recreates it).")
        return None
    others, ours = split_game_shortcuts(data['shortcuts'], slug)
    prev = next((e for e in ours if _shortcut_uid(e) == unsigned), ours[0] if ours else {})
    old_appids = [_shortcut_uid(e) for e in ours]

    entry = {
        'IsHidden': 0, 'AllowDesktopConfig': 1, 'AllowOverlay': 1, 'OpenVR': 0,
        'Devkit': 0, 'DevkitGameID': '', 'DevkitOverrideAppID': 0,
        'LastPlayTime': 0, 'FlatpakAppID': '', 'tags': {},
        'ShortcutPath': '', 'LaunchOptions': '', 'icon': '',
    }
    entry.update(prev)                     # keep everything the user set
    entry.update({                         # ...but these are ours
        'appid': _appid_signed(unsigned),
        'AppName': display_name,
        'Exe': f'"{exe_str}"',
        'StartDir': str(exe.parent),
    })
    if icon and not prev.get('icon'):
        entry['icon'] = icon
    if launch_options is not None:
        entry['LaunchOptions'] = launch_options
    data['shortcuts'] = {str(i): e for i, e in enumerate(others + [entry])}
    if not save_shortcuts(shortcuts_path, data):
        return None

    # Force the chosen Proton, redirect the prefix, and clean up the old entry's
    # forced-tool mapping so it doesn't dangle.
    if compat:
        for au in old_appids:
            if au != unsigned:
                _write_compat_mapping(au, None)
        tool = proton_tool_name(proton)
        if set_steam_compat_tool(unsigned, tool):
            log.print(f"  Steam: forced compat tool {tool}.")
        _redirect_compatdata(unsigned, game_dir)
    elif native:
        for au in {unsigned, *old_appids}:
            _write_compat_mapping(au, None)
    if artwork:
        _copy_grid_art(cfg_dir / 'grid', unsigned, artwork)

    verb = 'updated' if ours else 'added'
    log.print(f"  Steam: {verb} '{display_name}' natively (appid {unsigned}).")
    return unsigned


# Siblings, imported last: they import this module too, and every use
# below is inside a function, so the cycle resolves at call time.
from .registry import registry_get  # noqa: E402
from .runner import proton_tool_name  # noqa: E402
from .savedata import find_prefix_savedata  # noqa: E402
