"""Page cross-fade cost (w-218): a 3,000-game MainWindow, offscreen, 1440x900.
Times the grab() in go() and each ghost repaint, for Home <-> Library <-> Deals.
Budget: every tick under 16 ms. Prints JSON.

    python tools/bench_page_fade.py [games]
"""

import json
import os
import platform
import statistics
import sys
import time
from pathlib import Path

os.environ['QT_QPA_PLATFORM'] = 'offscreen'
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import tests.sandbox  # noqa: E402,F401  (a throwaway HOME: never the real library)
os.environ.pop('NEXUS_NO_MOTION', None)      # the sandbox sets it; this bench needs motion

TICKS = 12                                       # 220 ms at ~60 fps


def games(n):
    return [{'slug': f'g{i}', 'display_name': f'Game {i}', 'source': 'nexus', 'launcher': '/g',
             'last_played': f'2026-09-{1 + i % 28:02d}T10:00:00', 'playtime_minutes': i % 600}
            for i in range(n)]


def main():
    from PyQt6.QtWidgets import QApplication
    from nexus import gui as nx
    from nexus.gui import motion
    from tests.patching import set_gui
    app = QApplication([])
    set_gui('cli_json', lambda *a, **k: None)
    set_gui('CliQuery', lambda *a, **k: None)
    nx.LibraryPrefs.save = lambda self: None
    nx.MainWindow._poll_running = lambda self: None
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 3000
    win = nx.MainWindow()
    win.resize(1440, 900)
    win.show()
    win._on_library({'games': games(n), 'disks': []}, '')
    app.processEvents()
    grab, ticks = [], []
    route = [win.HOME, win.LIBRARY, win.DEALS, win.HOME]
    for rnd in range(6):                         # round 0 builds the pages: not measured
        for page in route:
            t0 = time.perf_counter()
            win.go(page)
            if rnd:
                grab.append((time.perf_counter() - t0) * 1000)
            ghosts = win.findChildren(motion._Ghost)
            for g in ghosts:
                g._anim.stop()
                for i in range(TICKS):
                    g.fade = 1 - (i + 1) / TICKS
                    t1 = time.perf_counter()
                    g.repaint()
                    app.processEvents()
                    if rnd:
                        ticks.append((time.perf_counter() - t1) * 1000)
                g.finish()
            app.processEvents()
    ticks.sort()
    grab.sort()
    from PyQt6.QtCore import PYQT_VERSION_STR, qVersion
    print(json.dumps({
        'python': platform.python_version(), 'qt': qVersion(), 'pyqt': PYQT_VERSION_STR,
        'games': n, 'go_with_grab_ms': {'mean': round(statistics.fmean(grab), 2), 'max': round(grab[-1], 2)},
        'ghost_tick_ms': {'mean': round(statistics.fmean(ticks), 3),
                          'p95': round(ticks[int(len(ticks) * .95) - 1], 3), 'max': round(ticks[-1], 3)},
        'budget_ms': 16, 'ok': ticks[-1] < 16}, indent=2))


if __name__ == '__main__':
    main()
