"""Store accounts Nexus signs in to itself (w-201: GOG). The sign-in code
comes on stdin (a prompt that doesn't echo on a terminal), never as an
argument: argv shows up in process lists and the GUI's job log."""

import json
import sys


def _say(as_json: bool, obj: dict, text: str, code: int = 0) -> None:
    print(json.dumps(obj) if as_json else text, file=sys.stdout if code == 0 or as_json
          else sys.stderr)
    if code:
        sys.exit(code)


def _fail(as_json: bool, e) -> None:
    _say(as_json, {'error': {'kind': e.kind, 'message': str(e)}}, str(e),
         2 if e.kind == 'input' else 1)


def _read_code() -> str:
    stdin = sys.stdin
    if stdin is None:
        return ''
    if stdin.isatty():
        import getpass
        return getpass.getpass("Paste the address GOG's page ended on (or its code): ")
    return stdin.readline()


def cmd_gog_sign_in(as_json: bool) -> None:
    from nexus.sources import gog
    try:
        res = gog.sign_in(_read_code())
    except gog.GogError as e:
        _fail(as_json, e)
        return
    _say(as_json, res, "Signed in to GOG. Run nexus-cli --gog-sync to read your games.")


def cmd_gog_sign_out(as_json: bool) -> None:
    from nexus.sources import gog
    gog.sign_out()
    _say(as_json, {'signed_in': False}, "Signed out of GOG; its game list is gone too.")


def _status_text(st: dict) -> str:
    if not st['signed_in']:
        return "Not signed in to GOG."
    line = f"Signed in to GOG: {st['count']} games"
    if st['synced_at']:
        from datetime import datetime
        line += f", read {datetime.fromtimestamp(st['synced_at']):%Y-%m-%d %H:%M}"
    if st['error']:
        line += f" ({st['error'].get('message')})"
    return line + '.'


def cmd_gog_sync(as_json: bool) -> None:
    from nexus.sources import gog
    try:
        res = gog.sync()
    except gog.GogError as e:
        _fail(as_json, e)
        return
    st = gog.status()
    if res['error']:
        _say(as_json, {**st, 'error': res['error']}, res['error']['message'], 1)
        return
    _say(as_json, st, _status_text(st))


def cmd_gog_status(as_json: bool) -> None:
    from nexus.sources import gog
    st = gog.status()
    _say(as_json, st, _status_text(st))


def cmd_gog_sign_in_url(as_json: bool) -> None:
    from nexus.sources import gog
    url = gog.auth_url()
    _say(as_json, {'url': url}, url)
