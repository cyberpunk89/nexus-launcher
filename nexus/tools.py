"""External tools Nexus can use but never installs or downloads."""

import re
import shutil
import subprocess

from nexus import features

# innoextract older than this reads GOG's Inno Setup 5.x installers but not
# the newer Inno builds other stores ship.
INNOEXTRACT_FULL = (1, 10)


def innoextract() -> dict | None:
    """{'path', 'version' (e.g. '1.9', '' if unreadable), 'full' (bool: 1.10
    or newer)} for the innoextract on PATH, else None. Linux only: on the
    Windows edition it is never looked for."""
    if not features.has('proton'):
        return None
    path = shutil.which('innoextract')
    if not path:
        return None
    try:
        r = subprocess.run([path, '--version'], capture_output=True, text=True, timeout=15)
        text = r.stdout if r.returncode == 0 else ''
    except (OSError, subprocess.TimeoutExpired):
        text = ''
    m = re.search(r'\d+(?:\.\d+)+', text.splitlines()[0] if text else '')
    version = m.group(0) if m else ''
    ver = tuple(int(p) for p in version.split('.')) if version else ()
    return {'path': path, 'version': version,
            'full': bool(ver) and ver >= INNOEXTRACT_FULL}
