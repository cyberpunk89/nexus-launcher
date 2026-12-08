"""Store accounts Nexus signs in to itself (w-201 GOG; w-227 table-driven
on sources/account.py). `--store-sign-in STORE` and friends. The sign-in code comes on stdin (a prompt that doesn't
echo on a terminal), never as an argument: argv shows up in process lists
and the GUI's job log."""

import importlib
import json
import sys

# store -> the module holding its ADAPTER (or the adapter itself; tests).
STORES = {'gog': 'nexus.sources.gog', 'epic': 'nexus.sources.epic'}


def adapter(store: str):
    a = STORES[store]
    return importlib.import_module(a).ADAPTER if isinstance(a, str) else a


def _say(as_json: bool, obj: dict, text: str, code: int = 0) -> None:
    print(json.dumps(obj) if as_json else text, file=sys.stdout if code == 0 or as_json
          else sys.stderr)
    if code:
        sys.exit(code)


def _fail(as_json: bool, e) -> None:
    _say(as_json, {'error': {'kind': e.kind, 'message': str(e)}}, str(e),
         2 if e.kind == 'input' else 1)


def _read_code(prompt: str) -> str:
    stdin = sys.stdin
    if stdin is None:
        return ''
    if stdin.isatty():
        import getpass
        return getpass.getpass(prompt)
    return stdin.readline()


def cmd_store_sign_in(store: str, as_json: bool) -> None:
    from nexus.sources import account
    a = adapter(store)
    try:
        res = account.sign_in(a, _read_code(a.PROMPT))
    except a.error as e:
        _fail(as_json, e)
        return
    _say(as_json, res, f"Signed in to {a.label}. Run nexus-cli --store-sync {store} "
                       "to read your games.")


def cmd_store_sign_out(store: str, as_json: bool) -> None:
    from nexus.sources import account
    a = adapter(store)
    account.sign_out(a)
    _say(as_json, {'signed_in': False}, f"Signed out of {a.label}; its game list is gone too.")


def _status_text(label: str, st: dict) -> str:
    if not st['signed_in']:
        return f"Not signed in to {label}."
    line = f"Signed in to {label}: {st['count']} games"
    if st['synced_at']:
        from datetime import datetime
        line += f", read {datetime.fromtimestamp(st['synced_at']):%Y-%m-%d %H:%M}"
    if st['error']:
        line += f" ({st['error'].get('message')})"
    return line + '.'


def cmd_store_sync(store: str, as_json: bool, args=None, base=None) -> None:
    """--store-sync STORE: read the account's games. With `args` and `base`
    (the CLI's) a good sync ends with an adoption pass: games another
    launcher installed are registered where they are (cli/adopt.py)."""
    from nexus.sources import account
    a = adapter(store)
    try:
        res = account.sync(a)
    except a.error as e:
        _fail(as_json, e)
        return
    st = account.status(a)
    if res['error']:
        _say(as_json, {**st, 'error': res['error']}, res['error']['message'], 1)
        return
    text = _status_text(a.label, st)
    if args is not None:
        from .adopt import adopt
        from nexus.sources import adopted_text
        got = adopt(store, args, base)
        st = {**st, **got}
        if got['adopted']:
            n, by = len(got['adopted']), got['adopted'][0].get('by', 'heroic')
            if not as_json:                     # the window's job reads this one line
                from .common import emit_event
                emit_event('adopted', {'store': store, 'count': n, 'by': by})
            text += "\n" + adopted_text(store, n, by)
    _say(as_json, st, text)


def cmd_store_status(store: str, as_json: bool) -> None:
    from nexus.sources import account
    a = adapter(store)
    st = account.status(a)
    _say(as_json, st, _status_text(a.label, st))


def cmd_store_sign_in_url(store: str, as_json: bool) -> None:
    url = adapter(store).auth_url()
    _say(as_json, {'url': url}, url)
