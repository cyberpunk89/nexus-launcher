"""Nexus as an AppImage (Linux, w-257; built by packaging/linux/build_appimage.py):
one file holding Python, Qt and this source, mounted under /tmp while it runs.

Paths inside the mount are gone once Nexus closes, so whatever is written down
(menu entries, the background agent, Sunshine) or outlives the window goes
through start(): a small script in the data folder that runs the AppImage. It
is rewritten when the file was moved, so everything that points at it follows.

An update replaces the file (replace_argv) and keeps the previous one beside
it as <name>.old."""

import os
import shlex
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CLI_FLAG = '--nexus-cli'        # AppRun's first argument for nexus-cli instead of the window
_WRITTEN: dict[Path, str] = {}

# $1 the window's pid, $2 the checked download, $3 this AppImage, $4 the
# agent's unit. A new file that can't run here is never put in place.
_REPLACE = """
i=0
while kill -0 "$1" 2>/dev/null; do
    i=$((i + 1)); [ "$i" -gt 300 ] && exit 1
    sleep 0.2
done
if cp -- "$2" "$3.new" && chmod 755 "$3.new" \\
        && "$3.new" --nexus-cli --help >/dev/null 2>&1 \\
        && mv -f -- "$3" "$3.old"; then
    if mv -f -- "$3.new" "$3"; then
        systemctl --user try-restart "$4" >/dev/null 2>&1
    else
        mv -f -- "$3.old" "$3"
    fi
else
    rm -f -- "$3.new"
fi
exec "$3"
"""


def image(environ=os.environ, root: Path = ROOT) -> Path | None:
    """The AppImage this copy runs from, else None. Another app's AppImage in
    the environment (Nexus started from a terminal inside one) doesn't count:
    this source has to be in its mount."""
    app, mount = environ.get('APPIMAGE'), environ.get('APPDIR')
    if not app or not mount or not root.is_relative_to(Path(mount).resolve()):
        return None
    return Path(app)


def writable(app: Path) -> bool:
    """Whether an update can replace the file."""
    return app.is_file() and os.access(app.parent, os.W_OK)


def start(name: str, app: Path, folder: Path) -> str:
    """The script in `folder` that runs `name` ('nexus' or 'nexus-cli') from
    the AppImage; the AppImage's own copy when it can't be written."""
    path = folder / name
    flag = f' {CLI_FLAG}' if name == 'nexus-cli' else ''
    text = (f'#!/bin/sh\n# Written by Nexus: runs the AppImage it was last started from.\n'
            f'exec {shlex.quote(str(app))}{flag} "$@"\n')
    if _WRITTEN.get(path) == text:
        return str(path)
    try:
        if not path.is_file() or path.read_text(encoding='utf-8') != text:
            folder.mkdir(parents=True, exist_ok=True)
            tmp = path.with_name(f'.{name}.{os.getpid()}')
            tmp.write_text(text, encoding='utf-8')
            tmp.chmod(0o755)
            os.replace(tmp, path)
    except (OSError, UnicodeError):
        return str(ROOT / 'bin' / name)
    _WRITTEN[path] = text
    return str(path)


def replace_argv(new, app: Path, unit: str) -> list[str]:
    """Once this process has gone: put the download in the AppImage's place
    and start it. Nothing changes when the new file doesn't run here."""
    return ['sh', '-c', _REPLACE, 'nexus-update', str(os.getpid()), str(new), str(app), unit]
