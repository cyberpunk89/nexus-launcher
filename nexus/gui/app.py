"""Start-up: the app icon and desktop entry, one instance per user, main()."""

import json
import os
import shutil
import subprocess
import sys
import time

from PyQt6.QtCore import pyqtSignal, QObject, QRectF, Qt, QTimer
from PyQt6.QtGui import QFont, QIcon, QPainter, QPixmap
from PyQt6.QtNetwork import QLocalServer, QLocalSocket
from PyQt6.QtWidgets import QApplication

from nexus import appimage, instance as instance_mod, net, paths as NX, platform
from nexus.features import has
from nexus.instance import INSTANCE, INSTANCE_MAX
from nexus.platform import profile
from nexus.report import crash

from . import seasons
from .common import (_REPO, APPLICATIONS_DIR, DATA_DIR, DESKTOP_PATH, ICON_PATH,
    LEGACY_DESKTOP, LOGO_SVG, alive)
from .theme import apply_appearance, build_stylesheet, FONTS, FS, resolve_fonts, scaled


def ensure_icon() -> str:
    """The app icon: assets/nexus.svg rendered to a 256 px PNG (docks,
    notifications and the desktop entry want a raster file). Re-rendered
    whenever the SVG is newer than the PNG. Needs a live QApplication."""
    try:
        svg_mtime = LOGO_SVG.stat().st_mtime
    except OSError:
        svg_mtime = None
    try:
        if ICON_PATH.exists() and (svg_mtime is None or ICON_PATH.stat().st_mtime >= svg_mtime):
            return str(ICON_PATH)
    except OSError:
        pass
    if svg_mtime is None:
        return str(ICON_PATH) if ICON_PATH.exists() else "applications-games"
    try:
        from PyQt6.QtSvg import QSvgRenderer
    except ImportError:                       # qt6-svg missing: use the theme's icon
        return str(ICON_PATH) if ICON_PATH.exists() else "applications-games"
    renderer = QSvgRenderer(str(LOGO_SVG))
    if not renderer.isValid():
        return str(ICON_PATH) if ICON_PATH.exists() else "applications-games"
    size = 256
    pm = QPixmap(size, size)
    pm.fill(Qt.GlobalColor.transparent)
    pt = QPainter(pm)
    pt.setRenderHint(QPainter.RenderHint.Antialiasing)
    renderer.render(pt, QRectF(0, 0, size, size))
    pt.end()
    # Qt's SVG renderer ignores the rounded clip-path, so round the corners
    # here (the logo's radius is 8 of 64).
    vb = renderer.viewBoxF()
    pm = rounded_pixmap(pm, size * 8 / (vb.width() or 64))
    try:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        tmp = ICON_PATH.with_suffix('.tmp.png')
        if pm.save(str(tmp), 'PNG'):
            os.replace(tmp, ICON_PATH)
            return str(ICON_PATH)
    except OSError:
        pass
    return "applications-games"


def display_name() -> str:
    """"Nexus", or "Nexus (Dev)" for a NEXUS_PROFILE copy."""
    return f"Nexus ({platform.PROFILE.title()})" if platform.PROFILE else "Nexus"


def refresh_start_scripts():
    """An AppImage that was moved: the menu entry, the agent and Sunshine
    start it through these two, which now point here (nexus/appimage.py)."""
    if appimage.image():
        platform.gui_command(_REPO)
        NX.cli_command()


def manager_exec() -> str:
    """Desktop-entry Exec for this app: `nexus` on PATH if there is one (e.g.
    the ~/.local/bin symlink), else the repo's bin/nexus — quoted per the
    Desktop Entry spec."""
    on_path = None if appimage.image() else shutil.which(NX.APP_ID)
    path = on_path or str(platform.gui_command(_REPO)[0] if appimage.image()
                          else _REPO / 'bin' / 'nexus')
    for ch in ('\\', '"', '`', '$'):
        path = path.replace(ch, '\\' + ch)
    env = '' if not platform.PROFILE or on_path else \
        f'env NEXUS_PROFILE={platform.PROFILE} '     # bin/nexus alone would be the main copy
    return f'{env}"{path}"'.replace('\\', '\\\\').replace('%', '%%')


# One Nexus per user. A second launch (nirinit restoring the session, Sunshine
# starting Theatre, a double click on the icon) hands its arguments to the
# running window and exits instead of opening another one.
# The socket path is INSTANCE (nexus/instance.py: the background agent
# forwards to it without Qt). No socket options on purpose: with them Qt
# builds the socket elsewhere and renames it over ours, so a second listen()
# would silently steal the name instead of failing.


def forward_to_running(argv: list[str]) -> bool:
    """Give argv to an already-running Nexus. True if one took it."""
    # Parented, not a local: a Windows pipe has no buffer, so the write
    # finishes only once the server reads it, and a socket collected before
    # then drops it. It goes away by itself when it disconnects.
    sock = QLocalSocket(QApplication.instance())
    sock.connectToServer(INSTANCE)
    if not sock.waitForConnected(300):
        sock.deleteLater()
        return False
    sock.disconnected.connect(sock.deleteLater)
    sock.write(json.dumps({'argv': argv}).encode() + b'\n')
    sock.flush()
    sock.waitForBytesWritten(1000)
    sock.disconnectFromServer()
    return True


class InstanceServer(QObject):
    """The running Nexus's end: emits each later launch's argv."""
    request = pyqtSignal(list)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.server = QLocalServer(self)
        self.server.newConnection.connect(self._accept)

    def listen(self, argv: list[str]) -> bool:
        """Become the instance. False if another one answered meanwhile (two
        launches at once) and took argv instead."""
        if os.path.isabs(INSTANCE):
            try:
                os.makedirs(os.path.dirname(INSTANCE), mode=0o700, exist_ok=True)
            except OSError:
                pass
        # Ask first: on Windows a second listen() on the same pipe name
        # succeeds, so a failed listen can't be how we notice another Nexus.
        if forward_to_running(argv):
            return False
        if self.server.listen(INSTANCE):
            return True
        QLocalServer.removeServer(INSTANCE)     # a stale socket from a crash
        self.server.listen(INSTANCE)
        return True

    def _accept(self):
        while (sock := self.server.nextPendingConnection()) is not None:
            buf = bytearray()

            def read(sock=sock, buf=buf):
                buf.extend(bytes(sock.readAll()))
                if len(buf) > INSTANCE_MAX:         # not a launch: drop it
                    buf.clear()
                    sock.abort()
                    return
                if b'\n' in buf:
                    line = bytes(buf).split(b'\n', 1)[0]
                    buf.clear()
                    try:
                        argv = json.loads(line).get('argv') or []
                    except (ValueError, AttributeError):
                        argv = []
                    self.request.emit([str(a) for a in argv])
            sock.readyRead.connect(read)
            # On Windows the pipe's readyRead can come after its disconnect, so
            # the socket lives a moment longer. A child timer dies with it.
            gone = QTimer(sock)
            gone.setSingleShot(True)
            gone.timeout.connect(sock.deleteLater)
            sock.disconnected.connect(lambda gone=gone: gone.start(2000))
            if sock.bytesAvailable():
                read()


def install_desktop_entry(icon: str):
    net.write_atomic(
        DESKTOP_PATH,
        "[Desktop Entry]\n"
        "Type=Application\n"
        f"Name={display_name()}\n"
        "GenericName=Game launcher\n"
        "Comment=Play and manage your games, install repacks, update Proton\n"
        f"Exec={manager_exec()}\n"
        f"Icon={icon}\n"
        "Categories=Game;\n"
        "Keywords=games;launcher;steam;proton;fitgirl;\n"
        "Terminal=false\n"
        f"StartupWMClass={NX.APP_ID}\n"
        "SingleMainWindow=true\n"
        "Actions=Theatre;\n"
        "\n"
        "[Desktop Action Theatre]\n"
        "Name=Theatre mode (TV)\n"
        f"Exec={manager_exec()} --theatre\n"
    )
    DESKTOP_PATH.chmod(0o644)
    try:
        LEGACY_DESKTOP.unlink()           # the pre-rename "FitGirl Manager" entry
    except OSError:
        pass
    if shutil.which('update-desktop-database'):
        try:
            subprocess.run(['update-desktop-database', str(APPLICATIONS_DIR)],
                           capture_output=True, timeout=15)
        except (OSError, subprocess.TimeoutExpired):
            pass


def _err(text: str) -> None:
    """Write to stderr when there is one: the frozen Windows GUI has none
    (sys.stderr is None), and a closed pipe must not raise either."""
    err = sys.stderr
    if err is None:
        return
    try:
        err.write(text if text.endswith('\n') else text + '\n')
        err.flush()
    except Exception:                        # noqa: BLE001
        pass


def current_page(win) -> str | None:
    """The page on screen as a name for a crash report ('system/health')."""
    try:
        page = win.current()
        if page == win.SYSTEM:
            return f"{page}/{win.system.section()}"
        if page is None and getattr(win, '_theatre', False):
            return 'theatre'
        return str(page) if page else None
    except Exception:                        # noqa: BLE001
        return None


def install_excepthook(win: 'MainWindow'):
    """An exception escaping a Qt slot aborts PyQt6 (qFatal) unless an
    excepthook is set. Log it (stderr, the Activity debug log), keep a crash
    file for a report, and say so in a toast; the app keeps running."""
    import traceback
    busy = []

    def hook(etype, value, tb):
        if issubclass(etype, KeyboardInterrupt):
            sys.__excepthook__(etype, value, tb)
            return
        text = ''.join(traceback.format_exception(etype, value, tb))
        _err(text)
        if busy:                             # failing inside the hook: stop here
            return
        busy.append(1)
        try:
            # Before the traceback joins the debug log, so the report's
            # recent log doesn't repeat it. record() never raises.
            cid = crash.record('gui-exception',
                               value if isinstance(value, BaseException) else text,
                               page=current_page(win),
                               log=win.activity.recent_debug(crash.LOG_LINES))
            win.activity._debug_append(None, f"\n[GUI error]\n{text}")
            actions = [("Details", lambda: (win.go(win.ACTIVITY),
                                            win.activity.show_debug(True)))]
            if cid:
                actions.append(("Report", lambda: win.open_report(cid)))
            win.toast(f"Something went wrong: {value or etype.__name__}", 'error',
                      actions, 10000)
        except Exception:                    # noqa: BLE001 — never raise from the hook
            pass
        finally:
            busy.clear()
    sys.excepthook = hook


class StallWatch(QObject):
    """The UI thread's heartbeat (w-101). Each beat re-arms faulthandler's
    timeout (crash.stall_beat), so if this thread stops answering for
    crash.STALL_SECONDS every thread's stack lands in native-<pid>.txt. A
    window that answers again marks the file so; stop() ends it when the
    event loop does, and a clean exit deletes the file (crash.disable_native).
    faulthandler's own thread does the waiting: no thread of ours."""

    def __init__(self, parent: QObject):
        super().__init__(parent)
        self.timer = QTimer(self)
        self.timer.setInterval(crash.BEAT_SECONDS * 1000)
        self.timer.timeout.connect(self._beat)

    def start(self) -> bool:
        """False when there's no native file to dump into."""
        if not crash.watch_stalls():
            return False
        self.timer.start()
        return True

    def stop(self):
        self.timer.stop()
        crash.stall_cancel()

    def _beat(self):
        crash.stall_beat()


def refresh_desktop_entry(icon: str, argv) -> bool:
    """Write the freedesktop launcher when it's missing, old or asked for.
    Not on Windows, where that file would only land in the Start Menu folder
    (its shortcuts are the installer's)."""
    if not has('desktop_entry'):
        return False
    stale = DESKTOP_PATH.exists() and \
        'SingleMainWindow' not in DESKTOP_PATH.read_text(encoding='utf-8')
    if not DESKTOP_PATH.exists() or stale or LEGACY_DESKTOP.exists() \
            or "--install-desktop" in argv:
        install_desktop_entry(icon)
        return True
    return False


def wait_for_exit(timeout: float = 15.0) -> None:
    """After a restart: wait until the old window stops listening, so this
    one becomes the instance instead of handing its argv to it and exiting."""
    end = time.monotonic() + timeout
    while instance_mod.window_running() and time.monotonic() < end:
        time.sleep(0.25)


def main():
    app = QApplication(sys.argv)
    argv = sys.argv[1:]
    instance = None
    if "--restarted" in argv:                # MainWindow.restart(): let the old one go
        argv.remove("--restarted")
        wait_for_exit()
    if "--install-desktop" not in argv:
        if forward_to_running(argv):
            return
        if "--leave-theatre" in argv:         # nothing running: nothing to leave
            return
        instance = InstanceServer(app)
        if not instance.listen(argv):
            return
        # This is the window: a segfault or qFatal from here on leaves
        # logs/reports/native-<pid>.txt for the next start to offer.
        # No Python qInstallMessageHandler: Qt's own threads (PipeWire's
        # PwEventLoop) log while holding a lock the UI thread can be waiting
        # for with the GIL held, and a Python handler needs the GIL: the
        # window froze for good (2026-11-12). Qt's default handler is C.
        crash.enable_native()
    app.setStyle('Fusion')
    return_freed_images()
    NX.migrate()                          # fitgirl-install dirs -> nexus (once)
    refresh_start_scripts()
    app.setApplicationName(display_name())
    # The Wayland app-id: lets niri/docks match the icon and lets users write
    # window rules for app-id="nexus".
    app.setDesktopFileName(NX.APP_ID)
    resolve_fonts()                       # before anything reads FONTS.ui
    prefs = LibraryPrefs()
    look_back = seasons.settle_prefs(prefs, profile.today())   # w-176/w-197: before the stylesheet,
    apply_appearance(prefs.appearance)            # so the restore costs no second restyle
    base = QFont(FONTS.ui)
    base.setPixelSize(scaled(FS['sm']))
    app.setFont(base)
    app.setStyleSheet(build_stylesheet())
    app.popup_rounder = PopupRounder(app)         # installed once the window is built

    icon = ensure_icon()
    app.setWindowIcon(QIcon(icon))
    refresh_desktop_entry(icon, sys.argv)
    if "--install-desktop" in sys.argv:
        if has('desktop_entry'):
            print(f"Installed {DESKTOP_PATH}")
        return

    win = MainWindow()
    app.popup_rounder.install(app)
    install_excepthook(win)
    win.setWindowIcon(QIcon(icon))
    if look_back:
        QTimer.singleShot(1200, lambda: alive(win) and win.toast(look_back))   # the event's text
    if "--hidden" not in argv or win.tray is None:    # --hidden: start in the tray
        win.show()
    QTimer.singleShot(0, win.ctrl.open)       # controllers once the window is up
    if instance is not None:
        instance.request.connect(win.handle_remote)
    if "--theatre" in argv:
        if win._first_run:
            win._theatre_wanted = True        # setup first, then Theatre (w-104)
        else:
            win.set_theatre(True)
    elif "--hidden" not in argv:
        win.theatre_on_start()                # Settings > Controls "Start Nexus in Theatre"
    # From here a UI thread that stops answering leaves its stack in the
    # native file (w-101); the window's own build isn't watched.
    watch = StallWatch(app)
    watch.start()                         # nothing without the native file (enable_native)
    code = app.exec()
    watch.stop()                          # teardown isn't watched: a kill there is no freeze
    # Tear the window down while Qt is still fully alive: left to PyQt's
    # atexit cleanup, a large widget tree can segfault in sip on the way out.
    win.deleteLater()
    app.processEvents()
    del win
    crash.disable_native()                # a clean exit: no crash to report
    sys.exit(code)


if __name__ == '__main__':
    main()


# Siblings, imported last: they import this module too, and every use
# below is inside a function, so the cycle resolves at call time.
from .art import return_freed_images, rounded_pixmap  # noqa: E402
from .prefs import LibraryPrefs  # noqa: E402
from .widgets import PopupRounder  # noqa: E402
from .window import MainWindow  # noqa: E402
