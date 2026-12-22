"""The Nexus-owned base launch profile (w-181).

One profile every following game starts from, kept by the CLI in
DATA_DIR/launch_base.json:

    {"version": 1, "rev": 7,
     "profile": {"env": [[K, V]], "wrappers": [argv], "args": [argv], "proton": str|null},
     "new_games": true,
     "imported": {"from": "protongen", "at": iso, "count": 5, "seen": false} | null,
     "pc": {"hdr": true|false|null, ...}}          # This PC corrections (w-182)

A game follows it through its registry key `launch_base` (follow, the rev
its launchers were last applied with, and its own changes, see
launchprofile.merge_profile). Its `launch` stays the full effective profile,
so every reader of entry['launch'] is unchanged. A base edit rebuilds the
stored `launch` of every following game under the registry lock; launch.sh
catches up at the game's next launch, Steam and Heroic at the next apply.
Only gated paths (features.has('launch_profiles')) create the file."""

import json
import os
import shutil
import sys
from datetime import datetime
from pathlib import Path

from nexus import features

from .common import atomic_write, DATA_DIR

BASE_FILE = 'launch_base.json'
_PROFILE_KEYS = ('env', 'wrappers', 'args', 'proton')
FOLLOW_SOURCE = 'base profile'


def base_path():
    return DATA_DIR / BASE_FILE


def _now() -> str:
    return datetime.now().isoformat(timespec='seconds')


def _clean(prof: dict | None) -> dict:
    prof = prof or {}
    return {'env': [[str(k), str(v)] for k, v in prof.get('env') or []],
            'wrappers': [str(t) for t in prof.get('wrappers') or []],
            'args': [str(t) for t in prof.get('args') or []],
            'proton': prof.get('proton') or None}


def _default() -> dict:
    return {'version': 1, 'rev': 0, 'profile': _clean(None), 'new_games': True,
            'imported': None, 'pc': {}}


def load_base() -> dict:
    """The base store, or an empty base (rev 0) when there is none yet.
    Never creates the file."""
    data = _default()
    try:
        raw = json.loads(base_path().read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return data
    if isinstance(raw, dict):
        for k in data:
            if k in raw:
                data[k] = raw[k]
        data['profile'] = _clean(data['profile'] if isinstance(data['profile'], dict) else None)
        data['rev'] = int(data['rev'] or 0)
        data['new_games'] = bool(data['new_games'])
        data['pc'] = data['pc'] if isinstance(data['pc'], dict) else {}
    return data


def _write(data: dict) -> None:
    base_path().parent.mkdir(parents=True, exist_ok=True)
    atomic_write(base_path(), json.dumps(data, indent=2))


def following(entry: dict | None) -> bool:
    return bool(((entry or {}).get('launch_base') or {}).get('follow'))


def _changes(lb: dict | None) -> dict:
    return {k: v for k, v in (lb or {}).items() if k in _CHANGE_KEYS}


def materialize(entry: dict, base: dict) -> dict:
    """A following game's full `launch`: the base with its changes, its own
    Proton pin kept."""
    old = entry.get('launch') or {}
    try:
        m = merge_profile(base['profile'], _changes(entry.get('launch_base')))
    except ValueError:                       # a stored change the launcher owns
        m = merge_profile(base['profile'], {})
    return {'proton': old.get('proton'), 'env': m['env'], 'wrappers': m['wrappers'],
            'args': m['args'], 'source': FOLLOW_SOURCE, 'updated_at': _now()}


def _same_line(a: dict, b: dict) -> bool:
    return (dict(map(tuple, a.get('env') or [])) == dict(map(tuple, b.get('env') or []))
            and list(a.get('wrappers') or []) == list(b.get('wrappers') or [])
            and list(a.get('args') or []) == list(b.get('args') or []))


def ensure_base() -> dict:
    """The base store, created on first use: protongen's default profile
    (state.toml `global_profile`, read-only) imported once, its Proton only
    when installed; games set up with that default (and still exactly it)
    then follow the base. Everyone else is left exactly as they are."""
    with registry_lock():
        if base_path().exists():
            return load_base()
        data = _default()
        data['rev'] = 1
        cfg = protongen_default_config()
        if cfg is not None:
            prof = profile_from_protongen_config(cfg)
            hit = proton_by_name(prof.get('proton'))
            prof['proton'] = hit.parent.name if hit else None
            data['profile'] = _clean(prof)
            reg = load_registry()
            merged = merge_profile(data['profile'], {})
            n = 0
            for e in reg['games'].values():
                launch = e.get('launch') or {}
                if (launch.get('source') == 'protongen default profile' and 'env' in launch
                        and not e.get('launch_base') and _same_line(launch, merged)):
                    e['launch_base'] = {'follow': True, 'rev': data['rev']}
                    n += 1
            if n:
                save_registry(reg)
            data['imported'] = {'from': 'protongen', 'at': _now(), 'count': n, 'seen': False}
        _write(data)
        return data


def save_base(profile: dict | None = None, **meta) -> int:
    """Write the base (a new `profile` bumps its rev and rebuilds the stored
    `launch` of every following game) and/or its settings: new_games,
    imported, pc. Returns the rev."""
    with registry_lock():
        data = ensure_base()
        for k in ('new_games', 'imported', 'pc'):
            if k in meta:
                data[k] = meta[k]
        if profile is not None:
            data['profile'] = _clean({**profile, 'proton': profile.get('proton',
                                                                       data['profile']['proton'])})
            data['rev'] += 1
        _write(data)
        if profile is not None:
            reg = load_registry()
            hit = False
            for e in reg['games'].values():
                if following(e):
                    e['launch'] = materialize(e, data)
                    hit = True
            if hit:
                save_registry(reg)
            from .steambase import regen_all     # w-240: Steam followers' hook files
            try:
                regen_all()
            except Exception:                    # noqa: BLE001 — never fail a base save
                pass
        return data['rev']


def changes_for(base_prof: dict, prof: dict, old: dict | None) -> dict | None:
    """The changes that make `prof` over the base, keeping the game's field
    changes (MangoHud items) as fields when they still hold."""
    fields = (old or {}).get('fields')
    if fields:
        d = diff_profile(merge_profile(base_prof, {'fields': fields}), prof)
        if d is not None:
            d = {**d, 'fields': fields}
            try:
                if _same_line(merge_profile(base_prof, d), prof):
                    return d
            except ValueError:
                pass
    return diff_profile(base_prof, prof)


def store_profile(slug: str, prof: dict) -> dict:
    """Store a game's new `launch` (apply._save_profile). A following game's
    becomes changes over the base; one the changes can't say (hand-ordered
    wrappers) stops following and keeps its exact profile."""
    if not (features.has('launch_profiles') and following(registry_get(slug))):
        update_registry_entry(slug, launch=prof)
        return prof
    with registry_lock():
        reg = load_registry()
        e = reg['games'].get(slug)
        if e is None:
            return prof
        lb = e.get('launch_base')
        if following(e):
            base = load_base()
            ch = changes_for(base['profile'], prof, lb)
            if ch is None:
                e.pop('launch_base', None)
                print(f"  '{slug}' no longer follows your base profile (its wrappers are in an "
                      f"order of their own); it keeps exactly these options.")
            else:
                m = merge_profile(base['profile'], ch)
                prof = {**prof, 'env': m['env'], 'wrappers': m['wrappers'], 'args': m['args']}
                e['launch_base'] = {k: v for k, v in lb.items() if k not in _CHANGE_KEYS}
                e['launch_base'].update(ch)
        e['launch'] = prof
        save_registry(reg)
        return prof


def _entry(reg: dict, slug: str) -> dict:
    e = reg['games'].get(slug)
    if e is None:
        raise KeyError(slug)
    return e


def follow(slug: str, on: bool, reset: bool = False) -> dict:
    """Start (keeping the game's own options as its changes, or with `reset`
    dropping them) or stop following the base. A game whose options can't be
    said as changes raises ValueError unless `reset`. Starting copies the
    base's Proton when the game has no pin of its own. Stopping keeps the
    exact profile. Returns the entry."""
    with registry_lock():
        base = ensure_base()
        reg = load_registry()
        e = _entry(reg, slug)
        if not on:
            if e.pop('launch_base', None) is not None:
                save_registry(reg)
            return e
        old = e.get('launch') or {}
        changes: dict | None = {}
        if not reset and profile_owns_options(old):
            changes = (changes_for(base['profile'], old, e.get('launch_base'))
                       if following(e) else diff_profile(base['profile'], old))
            if changes is None:
                raise ValueError(f"'{slug}' runs its wrappers in an order of its own, which "
                                 f"can't be kept on top of the base profile; "
                                 f"--reset-to-base {slug} starts it from the base instead")
        prev_rev = (e.get('launch_base') or {}).get('rev', 0)
        e['launch_base'] = {'follow': True, 'rev': prev_rev, **changes}
        e['launch'] = materialize(e, base)
        if not e['launch'].get('proton') and base['profile'].get('proton'):
            e['launch']['proton'] = base['profile']['proton']
        save_registry(reg)
        return e


def reset_to_base(slug: str, keys=()) -> dict:
    """Drop a following game's changes: all of them, or those named (a
    variable, a wrapper program, 'args', a compound variable's fields). A game
    that doesn't follow starts following, from the base. Raises ValueError for
    a name it doesn't change."""
    keys = list(keys or ())
    with registry_lock():
        base = ensure_base()
        reg = load_registry()
        e = _entry(reg, slug)
        if not following(e):
            if keys:
                raise ValueError(f"'{slug}' doesn't follow your base profile")
            return follow(slug, True, reset=True)
        lb = e['launch_base']
        fields = lb.get('fields') or {}
        # VAR.field: one item of a compound variable (MANGOHUD_CONFIG.position).
        items_ = [k for k in keys if '.' in k]
        keys = [k for k in keys if '.' not in k]
        unknown = [k for k in keys if k not in changed_keys(lb)]
        unknown += [k for k in items_ if k.partition('.')[2] not in fields.get(
            k.partition('.')[0], {})]
        if unknown:
            raise ValueError(f"'{slug}' doesn't change {', '.join(unknown)}")
        for k in items_:
            var, _dot, field = k.partition('.')
            fields[var].pop(field, None)
            if not fields[var]:
                del fields[var]
        if not keys and not items_:
            keys = changed_keys(lb)
        drop = set(keys)
        if 'env' in lb:
            lb['env'] = [p for p in lb['env'] if p[0] not in drop]
        if 'unset' in lb:
            lb['unset'] = [k for k in lb['unset'] if k not in drop]
        if 'wrappers' in lb:
            lb['wrappers'] = [s for s in lb['wrappers'] if os.path.basename(s[0]) not in drop]
        if 'args' in drop:
            lb.pop('args', None)
        if 'fields' in lb:
            lb['fields'] = {v: f for v, f in lb['fields'].items() if v not in drop}
        if 'place' in lb:                   # a reset wrapper's slot goes with it
            lb['place'] = {n: w for n, w in lb['place'].items() if n not in drop}
        for k in ('env', 'unset', 'wrappers', 'fields', 'place'):
            if k in lb and not lb[k]:
                del lb[k]
        e['launch'] = materialize(e, base)
        save_registry(reg)
        return e


def game_state(entry: dict | None) -> str:
    """'follow' (on the base), 'own' (options of its own), 'plain' (none:
    Steam/Heroic keep theirs)."""
    if following(entry):
        return 'follow'
    return 'own' if profile_owns_options((entry or {}).get('launch')) else 'plain'


def counts(reg: dict | None = None) -> dict:
    games = (reg or load_registry())['games'].values()
    fol = [e for e in games if following(e)]
    from .steambase import follower_count
    try:
        steam = follower_count()
    except Exception:                            # noqa: BLE001 — a count, never fatal
        steam = 0
    return {'follow': len(fol),
            'own_changes': sum(1 for e in fol if count_changes(_changes(e['launch_base']))),
            'not_following': len(games) - len(fol),
            'steam': steam, 'reach': len(fol) + steam}


def stale(entry: dict, base: dict | None = None) -> bool:
    """A following game whose Steam/Heroic entries are older than the base."""
    base = base or load_base()
    return following(entry) and int(entry['launch_base'].get('rev') or 0) < base['rev']


def mark_applied(slug: str, everywhere: bool = True, rev: int | None = None) -> None:
    """Record that a following game's launchers carry base `rev` (read
    before they were written, so a base edit meanwhile still reads stale):
    launch.sh only, or (`everywhere`) Steam and Heroic too."""
    with registry_lock():
        reg = load_registry()
        e = reg['games'].get(slug)
        if not following(e):
            return
        rev = load_base()['rev'] if rev is None else rev
        e['launch_base']['sh_rev'] = rev
        if everywhere:
            e['launch_base']['rev'] = rev
        save_registry(reg)


def ensure_launchers_current(slug: str, config: dict) -> bool:
    """Before a launch: a following game's launch.sh rewritten when the base
    changed since it was written. Steam and Heroic wait for an apply (Steam
    must be closed for that). True when it rewrote."""
    entry = registry_get(slug)
    if not following(entry) or not entry.get('launcher'):
        return False
    rev = load_base()['rev']
    lb = entry['launch_base']
    if int(lb.get('sh_rev', lb.get('rev')) or 0) >= rev:
        return False
    regen_launch_sh(entry, config, resolve_game_proton(entry, config, quiet=True))
    mark_applied(slug, everywhere=not (entry.get('steam_appid') or entry.get('heroic_app_name')),
                 rev=rev)
    return True


def offer_base_on_install() -> bool:
    """Whether the app and the agent pass --use-base-profile: new games
    follow the base, and there is one (its file, or protongen's default
    still to import)."""
    if base_path().exists():
        base = load_base()
        return base['new_games'] and not profile_is_empty(base['profile'])
    return protongen_default_config() is not None


def base_for_install(prev: dict | None) -> dict | None:
    """The base a game being installed starts following, or None: only a
    new game (an update keeps what the game has, Steam's and Heroic's own
    options included) and only a base that sets something."""
    if prev or not features.has('launch_profiles'):
        return None
    base = ensure_base()
    return None if profile_is_empty(base['profile']) else base


def launcher_options(slug: str, entry: dict, cache: dict | None = None) -> list[str]:
    """The launchers ('Steam', 'Heroic') holding launch options a plain game
    got there, not from Nexus: its Steam shortcut's LaunchOptions (more than
    %command%), its Heroic GamesConfig's variables, wrappers, arguments or
    MangoHud. Read only; `cache` keeps shortcuts.vdf between games."""
    cache = {} if cache is None else cache
    out = []
    if 'shortcuts' not in cache:
        cfg = find_steam_userdata()
        cache['shortcuts'] = load_shortcuts(Path(cfg) / 'shortcuts.vdf') if cfg else None
    sc = cache['shortcuts']
    if sc:
        _others, ours = split_game_shortcuts(sc.get('shortcuts') or {}, slug)
        if any(str(e.get('LaunchOptions') or '').strip() not in ('', '%command%')
               for e in ours):
            out.append('Steam')
    if 'heroic' not in cache:
        cache['heroic'] = find_heroic_config()
    if cache['heroic']:
        name = entry.get('heroic_app_name') or _heroic_app_name(slug)
        try:
            gc = json.loads((Path(cache['heroic']) / 'GamesConfig' / f'{name}.json')
                            .read_text(encoding='utf-8'))
        except (OSError, ValueError):
            gc = None
        inner = gc.get(name) if isinstance(gc, dict) else None
        if isinstance(inner, dict) and (
                inner.get('enviromentOptions') or inner.get('wrapperOptions')
                or str(inner.get('launcherArgs') or '').strip() or inner.get('showMangohud')):
            out.append('Heroic')
    return out


def apply_base_all(config: dict) -> dict:
    """Every game without options of its own starts following the base; then
    every following game's launchers (launch.sh, Steam, Heroic) are
    rewritten. Games with their own options, in Nexus or set in Steam /
    Heroic (launcher_options), are left alone (`kept_plain`: the slugs kept
    as they are)."""
    ensure_base()
    followed, kept = [], []
    cache: dict = {}
    for slug, e in sorted(load_registry()['games'].items()):
        st = game_state(e)
        if st == 'plain' and launcher_options(slug, e, cache):
            kept.append(slug)
        elif st == 'plain':
            follow(slug, True)
            followed.append(slug)
        elif st == 'own':
            kept.append(slug)
    for slug, e in sorted(load_registry()['games'].items()):
        if following(e):
            cmd_apply(slug, config)
    return {'followed': followed, 'kept_plain': kept}


# ---- the CLI ----------------------------------------------------------------

def _show(prof: dict) -> str:
    return format_launch_options(prof) or '(no options)'


def base_info(reg: dict | None = None) -> dict:
    """--base-profile --json."""
    base = ensure_base()
    reg = reg or load_registry()
    merged = merge_profile(base['profile'], {})
    return {'profile': base['profile'], 'launch_options': format_launch_options(merged),
            'rev': base['rev'], 'imported': base['imported'], 'new_games': base['new_games'],
            'counts': counts(reg),
            'games': {s: game_state(e) for s, e in sorted(reg['games'].items())},
            'this_pc': (pc := this_pc_facts(base)),
            'tiles': tiles(pc, None, merged, None, scope='base')}


def this_pc_facts(base: dict | None = None) -> dict:
    """tips.this_pc with the user's corrections from the base store."""
    from nexus import tips
    return tips.this_pc((base or load_base()).get('pc'))


def game_tiles(entry: dict, prof: dict, lsfg: dict | None = None) -> dict:
    """--show-launch's this_pc, game_facts and tiles for a game: PCGamingWiki
    from its cache only, the DLLs from a bounded scan of the exe's folder."""
    from nexus import compat, tips
    base = ensure_base()
    pc = this_pc_facts(base)
    exe = _entry_paths(entry)[0]
    dlls = tips.scan_game_dlls(exe.parent) if exe and exe.parent.is_dir() else {}
    facts = game_facts(compat.pcgw_cached(compat.store_appid(
        {'umu_gameid': entry.get('umu_gameid')})), dlls)
    changes = _changes(entry.get('launch_base')) if following(entry) else None
    return {'this_pc': pc, 'game_facts': facts,
            'tiles': tiles(pc, facts, {**prof, 'lsfg': lsfg}, changes, scope='game')}


def cmd_base_profile(as_json: bool = False) -> None:
    info = base_info()
    if as_json:
        print(json.dumps(info))
        return
    c = info['counts']
    print(f"Base launch profile (rev {info['rev']}):")
    print(f"  {info['launch_options'] or '(no options)'}")
    if info['profile']['proton']:
        print(f"  Proton: {info['profile']['proton']}")
    print(f"  Followed by {c['follow']} game(s) ({c['own_changes']} with changes of their own); "
          f"{c['not_following']} don't follow it.")
    print(f"  New games: {'follow it' if info['new_games'] else 'start plain'}")
    if info['imported'] and not info['imported'].get('seen'):
        print("  Imported from protongen's default profile.")


def _saved(rev: int) -> None:
    n = counts()['reach']
    print(f"Saved (rev {rev}) · reaches {n} game{'s' * (n != 1)} at their next launch.")


def cmd_set_base(text: str) -> None:
    """The base from a launch line (or a protongen share code)."""
    base = ensure_base()
    try:
        if text.strip().startswith(PROTONGEN_CODE_PREFIX):
            _name, prof = decode_protongen_code(text)
        else:
            prof = parse_launch_options(text)
    except LaunchParseError as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)
    if prof.get('proton'):
        hit = proton_by_name(prof['proton'])
        if not hit:
            print(f"  [!] Proton '{prof['proton']}' is not installed — keeping the base's.")
        prof['proton'] = hit.parent.name if hit else base['profile']['proton']
    else:
        prof['proton'] = base['profile']['proton']
    rev = save_base(prof)
    print(f"Base launch profile: {_show(prof)}")
    _saved(rev)


def cmd_base_perf(items: list[str]) -> None:
    """Performance switches on the base (--perf for every following game)."""
    base = ensure_base()
    if not items:
        print(json.dumps(perf_state(base['profile']), indent=1))
        return
    try:
        changes = parse_perf_args(items)
    except LaunchParseError as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(2)
    if 'lsfg' in changes:
        print("lsfg= is per game (lsfg-vk matches the game's exe): use --perf SLUG lsfg=…",
              file=sys.stderr)
        sys.exit(2)
    for tool in [t for t in (('gamescope' if changes.get('gamescope') else None),
                             changes.get('mode') if changes.get('mode') in PERF_MODES else None,
                             'mangohud' if changes.get('mangohud') else None) if t]:
        if not shutil.which(tool):
            print(f"{tool} isn't installed.", file=sys.stderr)
            sys.exit(1)
    new = apply_perf(base['profile'], changes)
    rev = save_base(new)
    print(f"Base launch profile: {_show(new)}")
    _saved(rev)


def cmd_base_edit(try_env=(), try_unset=(), try_wrapper=(), try_place=()) -> None:
    """--try-env/--try-unset/--try-wrapper (placed by --try-place) merged
    into the base for good."""
    if not (try_env or try_unset or try_wrapper or try_place):
        print("--base-edit needs at least one --try-env, --try-unset, --try-wrapper or "
              "--try-place", file=sys.stderr)
        sys.exit(2)
    base = ensure_base()
    try:
        new = try_profile(base['profile'], try_env, try_unset, try_wrapper, try_place)
    except ValueError as e:
        print(str(e), file=sys.stderr)
        sys.exit(2)
    rev = save_base({k: new[k] for k in _PROFILE_KEYS})
    print(f"Base launch profile: {_show(new)}")
    _saved(rev)


def _on_off(value: str, flag: str) -> bool:
    v = (value or '').strip().lower()
    if v not in ('on', 'off'):
        print(f"{flag} takes on or off", file=sys.stderr)
        sys.exit(2)
    return v == 'on'


def cmd_base_new_games(value: str) -> None:
    on = _on_off(value, '--base-new-games')
    save_base(None, new_games=on)
    print("New games follow your base profile." if on else "New games start plain.")


def cmd_base_seen() -> None:
    """Settings' "Got it" on the one-time "Imported from protongen" note."""
    base = ensure_base()
    if base['imported'] and not base['imported'].get('seen'):
        save_base(None, imported={**base['imported'], 'seen': True})


def cmd_follow_base(slug: str, value: str, config: dict, reset: bool = False) -> None:
    on = _on_off(value, '--follow-base')
    if registry_get(slug) is None:
        print(f"'{slug}' is not a managed game (see --list)", file=sys.stderr)
        sys.exit(1)
    try:
        e = follow(slug, on, reset=reset)
    except ValueError as err:
        print(str(err), file=sys.stderr)
        sys.exit(1)
    if on:
        print(f"'{slug}' follows your base profile:")
        print(f"  {_show(e['launch'])}")
        if e['launch'].get('proton'):
            print(f"  Proton: {e['launch']['proton']}")
    else:
        print(f"'{slug}' no longer follows your base profile; it keeps its options.")
    cmd_apply(slug, config)


def cmd_reset_to_base(slug: str, keys: list[str], config: dict) -> None:
    if registry_get(slug) is None:
        print(f"'{slug}' is not a managed game (see --list)", file=sys.stderr)
        sys.exit(1)
    try:
        e = reset_to_base(slug, keys)
    except ValueError as err:
        print(str(err), file=sys.stderr)
        sys.exit(1)
    print(f"'{slug}' is back on your base profile"
          + (f" for {', '.join(keys)}" if keys else '') + ':')
    print(f"  {_show(e['launch'])}")
    cmd_apply(slug, config)


def cmd_apply_base_all(config: dict, as_json: bool = False) -> None:
    import contextlib
    # The launchers' progress lines go to stderr when stdout carries JSON.
    with contextlib.redirect_stdout(sys.stderr) if as_json else contextlib.nullcontext():
        res = apply_base_all(config)
    if as_json:
        print(json.dumps(res))
        return
    print(f"{len(res['followed'])} game(s) now follow your base profile; "
          f"{len(res['kept_plain'])} with options of their own (in Nexus, Steam or Heroic) "
          "were left alone.")


def cmd_this_pc(as_json: bool = False) -> None:
    pc = this_pc_facts(ensure_base())
    if as_json:
        print(json.dumps(pc))
        return
    gpu = '/'.join(v for v in ('amd', 'nvidia', 'intel') if pc[v]).upper() or 'unknown'
    gen = f" ({pc['gen']})" if pc['gen'] else ''
    print(f"GPU: {gpu}{gen} · ray tracing {'yes' if pc['rt'] else 'no'}")
    print(f"HDR display: {'yes' if pc['hdr'] else 'no'} · Wayland: "
          f"{'yes' if pc['wayland'] else 'no'} · ntsync: {'yes' if pc['ntsync'] else 'no'}")
    print("Tools: " + (', '.join(n for n, ok in pc['tools'].items() if ok) or 'none'))
    if pc['overrides']:
        print("Corrected by you: " + ', '.join(f"{k}={v}" for k, v in pc['overrides'].items()))


def cmd_this_pc_set(items: list[str]) -> None:
    """--this-pc-set KEY=on|off|auto (gpu_gen=rdna4|…|auto): correct what
    Nexus detected about this PC; auto goes back to detection."""
    from nexus import tips
    base = ensure_base()
    pc = dict(base.get('pc') or {})
    for item in items:
        key, sep, val = item.partition('=')
        key, val = key.strip().lower(), val.strip().lower()
        if not sep or key not in tips.PC_KEYS:
            print(f"--this-pc-set takes KEY=on|off|auto with KEY one of "
                  f"{', '.join(tips.PC_KEYS)} (gpu_gen=GEN|auto), got {item!r}", file=sys.stderr)
            sys.exit(2)
        if val == 'auto':
            pc.pop(key, None)
        elif key == 'gpu_gen':
            if val not in tips.GENS:
                print(f"gpu_gen is one of {', '.join(tips.GENS)} or auto", file=sys.stderr)
                sys.exit(2)
            pc[key] = val
        elif val in ('on', 'off'):
            pc[key] = val == 'on'
        else:
            print(f"{key}= is on, off or auto", file=sys.stderr)
            sys.exit(2)
    save_base(None, pc=pc)
    print("This PC: " + (', '.join(f"{k}={v}" for k, v in pc.items()) or 'as detected'))


# Siblings, imported last: they import this module too, and every use
# below is inside a function, so the cycle resolves at call time.
from nexus.launchtiles import game_facts, tiles  # noqa: E402
from .apply import _entry_paths, cmd_apply, profile_owns_options, regen_launch_sh  # noqa: E402
from .launchprofile import (_CHANGE_KEYS, apply_perf, changed_keys, count_changes,
    decode_protongen_code, diff_profile, format_launch_options, LaunchParseError,
    merge_profile, parse_launch_options, parse_perf_args, PERF_MODES, perf_state,
    profile_from_protongen_config, profile_is_empty, PROTONGEN_CODE_PREFIX,
    protongen_default_config, try_profile)  # noqa: E402
from .registry import (load_registry, registry_get, registry_lock, save_registry,
    update_registry_entry)  # noqa: E402
from .runner import proton_by_name, resolve_game_proton  # noqa: E402
from .heroic import _heroic_app_name, find_heroic_config  # noqa: E402
from .steam import find_steam_userdata, load_shortcuts, split_game_shortcuts  # noqa: E402
