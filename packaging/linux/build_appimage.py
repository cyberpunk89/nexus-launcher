"""Build the Linux AppImage: Python, Qt, SDL2 and this source in one file.

    python packaging/linux/build_appimage.py [--out dist] [--work build/appimage]

    dist/nexus-launcher-<version>-x86_64.AppImage

Not frozen: a relocatable CPython (python-build-standalone) runs the same
bin/nexus and bin/nexus-cli as a git clone does. What is downloaded is pinned
here by SHA-256 (PINS) and in build-constraints.txt. Build on the oldest
distro to support: PyQt6's wheels need glibc 2.34, and the X11 libraries Qt
needs but some distros lack (XCB) are copied from the build machine, which
also needs patchelf.

To update a pin: the release page, or `gh api repos/<repo>/releases`, shows
each file's digest."""

import argparse
import hashlib
import os
import re
import shutil
import subprocess
import sys
import tarfile
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
PINS = {        # file name: (url, sha256)
    'python.tar.gz': (
        'https://github.com/astral-sh/python-build-standalone/releases/download/20261215/'
        'cpython-3.13.18%2B20261215-x86_64-unknown-linux-gnu-install_only_stripped.tar.gz',
        'ff74eb4cbfedf13968cb04545b4626bbcd1c05bf976f7dbaa625cb5143ef44b7'),
    'appimagetool': (
        'https://github.com/AppImage/appimagetool/releases/download/1.9.1/'
        'appimagetool-x86_64.AppImage',
        'ed4ce84f0d9caff66f50bcca6ff6f35aae54ce8135408b3fa33abfc3cb384eb0'),
    'runtime': (        # static: needs no libfuse2 on the user's machine
        'https://github.com/AppImage/type2-runtime/releases/download/20251108/runtime-x86_64',
        '2fca8b443c92510f1483a883f60061ad09b46b978b2631c807cd873a47ec260d'),
}
SOURCE = ('bin', 'nexus', 'assets', 'LICENSE', 'PRIVACY.md', 'config.example.toml',
          'docs/CREDITS.md')
XCB = ('libxcb-cursor.so.0', 'libxcb-icccm.so.4', 'libxcb-image.so.0', 'libxcb-keysyms.so.1',
       'libxcb-render-util.so.0', 'libxcb-util.so.1', 'libxcb-xkb.so.1', 'libxkbcommon-x11.so.0')
LIB_DIRS = ('/usr/lib/x86_64-linux-gnu', '/usr/lib64', '/usr/lib')
# Qt parts Nexus never loads (as in packaging/windows/nexus.spec)
QT_DROP = re.compile(r'(Qt6?(WebEngine|WebChannel|Quick|Qml|Pdf|Designer|3D|Charts|DataVis|'
                     r'VirtualKeyboard|Bluetooth|Nfc|Positioning|Sensors|SerialPort|RemoteObjects|'
                     r'TextToSpeech|Sql|Test|Help)|^(qml|translations|qsci|bindings|lupdate|uic)$'
                     r'|^(sqldrivers|designer|qmltooling|qmllint|qmlls|virtualkeyboard|webview|'
                     r'sceneparsers|renderers|geometryloaders|position|sensors|texttospeech)$)')
# ... but the FFmpeg plugin (trailers, sounds) is linked against these.
QT_KEEP = re.compile(r'^Qt6(Qml|QmlMeta|QmlModels|QmlWorkerScript|Quick)$')
PY_DROP = ('test', 'idlelib', 'tkinter', 'turtledemo', 'ensurepip', 'lib2to3', 'pydoc_data')


def appimage_name(version: str) -> str:
    return f'nexus-launcher-{version}-x86_64.AppImage'


def version() -> str:
    text = (ROOT / 'nexus' / '__init__.py').read_text(encoding='utf-8')
    return re.search(r"^__version__\s*=\s*['\"]([^'\"]+)", text, re.M).group(1)


def fetch(name: str, cache: Path) -> Path:
    url, want = PINS[name]
    path = cache / f'{want[:16]}-{name}'
    if not path.is_file():
        print(f"downloading {url}")
        with urllib.request.urlopen(url, timeout=120) as r:
            blob = r.read()
        got = hashlib.sha256(blob).hexdigest()
        if got != want:
            raise SystemExit(f"{name}: sha256 {got} != pinned {want}")
        cache.mkdir(parents=True, exist_ok=True)
        path.write_bytes(blob)
    return path


def stage_source(app: Path, root: Path = ROOT) -> None:
    """The tracked files of SOURCE (as they are in the working tree) into
    usr/nexus, and what an AppDir needs at its top."""
    names = subprocess.run(['git', '-C', str(root), 'ls-files', '-z', '--', *SOURCE],
                           check=True, capture_output=True, text=True).stdout.split('\0')
    for name in filter(None, names):
        dest = app / 'usr' / 'nexus' / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(root / name, dest)
    shutil.copy2(HERE / 'AppRun', app / 'AppRun')
    shutil.copy2(HERE / 'nexus.desktop', app / 'nexus.desktop')
    shutil.copy2(root / 'assets' / 'nexus.svg', app / 'nexus.svg')


def stage_python(app: Path, cache: Path) -> Path:
    """Python with PyQt6 and vdf, less what Nexus never loads; -> its
    site-packages."""
    with tarfile.open(fetch('python.tar.gz', cache)) as t:
        t.extractall(app / 'usr', filter='data')          # usr/python
    home = app / 'usr' / 'python'
    python = home / 'bin' / 'python3'
    subprocess.run([str(python), '-I', '-m', 'pip', 'install', '--only-binary', ':all:',
                    '--no-compile', '--disable-pip-version-check',
                    '-r', str(ROOT / 'requirements.txt'), 'pysdl2-dll',
                    '-c', str(HERE / 'build-constraints.txt')], check=True)
    lib = next((home / 'lib').glob('python3.*'))
    site = lib / 'site-packages'
    sdl = next(site.glob('sdl2dll/**/libSDL2-2*.so*'))
    (app / 'usr' / 'lib').mkdir(parents=True, exist_ok=True)
    shutil.copy2(sdl, app / 'usr' / 'lib' / 'libSDL2-2.0.so.0')
    drop = [lib / n for n in PY_DROP] + [home / 'include', home / 'share']
    drop += [*site.glob('sdl2dll'), *site.glob('pip'), *site.glob('pip-*')]
    qt = site / 'PyQt6'
    drop += [p for d in (qt, qt / 'Qt6', qt / 'Qt6' / 'lib', qt / 'Qt6' / 'plugins')
             for p in d.iterdir()
             if QT_DROP.search(name := p.name.removeprefix('lib').split('.')[0])
             and not (d.name == 'lib' and QT_KEEP.match(name))]
    for p in drop:
        if p.is_dir() and not p.is_symlink():
            shutil.rmtree(p)
        else:
            p.unlink(missing_ok=True)
    return site


def stage_xcb(site: Path) -> None:
    """Qt's X11 plugin needs these; not every distro installs them."""
    qt_lib = site / 'PyQt6' / 'Qt6' / 'lib'
    for name in XCB:
        src = next((Path(d) / name for d in LIB_DIRS if (Path(d) / name).exists()), None)
        if src is None:
            raise SystemExit(f"{name} isn't on this machine (Ubuntu: libxcb-cursor0, "
                             f"libxcb-icccm4, libxcb-image0, libxcb-keysyms1, "
                             f"libxcb-render-util0, libxcb-util1, libxcb-xkb1, "
                             f"libxkbcommon-x11-0)")
        dest = qt_lib / name
        shutil.copyfile(src.resolve(), dest)
        dest.chmod(0o755)
        subprocess.run(['patchelf', '--set-rpath', '$ORIGIN', str(dest)], check=True)


def check(app: Path, site: Path) -> None:
    """The staged copy runs, and Qt's plugins find their libraries."""
    env = {**os.environ, 'APPDIR': str(app), 'QT_QPA_PLATFORM': 'offscreen'}
    subprocess.run([str(app / 'AppRun'), '--nexus-cli', '--help'], check=True, env=env,
                   stdout=subprocess.DEVNULL)
    subprocess.run([str(app / 'usr/python/bin/python3'), '-I', '-c',
                    'import vdf; from PyQt6 import QtWidgets, QtSvg, QtNetwork, QtMultimedia; '
                    'QtWidgets.QApplication([])'], check=True, env=env)
    plugins = site / 'PyQt6' / 'Qt6' / 'plugins'
    for lib in (plugins / 'platforms' / 'libqxcb.so', *plugins.glob('platforms/libqwayland*.so'),
                *plugins.glob('multimedia/*.so')):
        out = subprocess.run(['ldd', str(lib)], capture_output=True, text=True,
                             env={**os.environ, 'LC_ALL': 'C'}).stdout
        # A Qt library from this machine means ours is missing.
        missing = {ln.split()[0] for ln in out.splitlines() if 'not found' in ln
                   or (ln.strip().startswith('libQt6') and str(app) not in ln)}
        if missing:
            raise SystemExit(f"{lib.name} doesn't find {', '.join(sorted(missing))}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('--out', type=Path, default=ROOT / 'dist')
    ap.add_argument('--work', type=Path, default=ROOT / 'build' / 'appimage',
                    help='downloads (kept) and the staged folder (made anew)')
    a = ap.parse_args()
    if sys.platform != 'linux' or os.uname().machine != 'x86_64':
        raise SystemExit("The AppImage is built on x86-64 Linux.")
    if not shutil.which('patchelf'):
        raise SystemExit("patchelf is needed.")
    app, cache = a.work.resolve() / 'AppDir', a.work.resolve() / 'downloads'
    if app.exists():
        shutil.rmtree(app)
    app.mkdir(parents=True)
    site = stage_python(app, cache)
    stage_xcb(site)
    stage_source(app)
    subprocess.run([str(app / 'usr/python/bin/python3'), '-I', '-m', 'compileall', '-q', '-j', '0',
                    '--invalidation-mode', 'unchecked-hash', str(app / 'usr')], check=False,
                   stdout=subprocess.DEVNULL)
    check(app, site)
    tool, runtime = fetch('appimagetool', cache), fetch('runtime', cache)
    tool.chmod(0o755)
    a.out.mkdir(parents=True, exist_ok=True)
    out = a.out.resolve() / appimage_name(version())
    subprocess.run([str(tool), '--appimage-extract-and-run', '--no-appstream',
                    '--runtime-file', str(runtime), str(app), str(out)],
                   check=True, env={**os.environ, 'ARCH': 'x86_64'})
    out.chmod(0o755)
    print(f"{out} ({out.stat().st_size / 1e6:.0f} MB)")


if __name__ == '__main__':
    main()
