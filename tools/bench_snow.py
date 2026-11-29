"""Snowfall cost (w-177): per tick (advance + repaint of the dirty region) over
a real GradientBackground, offscreen, Festive applied. Prints JSON.

    python tools/bench_snow.py            # 1440x900 and 1920x1080
    python tools/bench_snow.py 1920 1080
"""

import json
import os
import platform
import random
import statistics
import sys
import time
from pathlib import Path

os.environ['QT_QPA_PLATFORM'] = 'offscreen'
os.environ.pop('NEXUS_NO_MOTION', None)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

WARM, TICKS = 30, 300


def cpu_name() -> str:
    try:
        for line in Path('/proc/cpuinfo').read_text().splitlines():
            if line.startswith('model name'):
                return line.split(':', 1)[1].strip()
    except OSError:
        pass
    return platform.processor() or platform.machine()


def bench(w: int, h: int) -> dict:
    from PyQt6.QtGui import QRegion
    from PyQt6.QtWidgets import QApplication
    from nexus.gui import snow, theme
    from nexus.gui.widgets import GradientBackground
    theme.apply_appearance({**theme.APPEARANCE_DEFAULT, **theme.PRESETS['festive'][1]})
    host = GradientBackground()
    host.resize(w, h)
    layer = snow.SnowLayer(host)
    layer.set_mode('still')                      # no timer: the bench drives the ticks
    host.show()
    QApplication.processEvents()
    layer.set_mode('still')
    rng, dt, ms = random.Random(3), snow.TICK_MS / 1000, []
    cpu0 = time.process_time()
    for i in range(WARM + TICKS):
        t0 = time.perf_counter()
        old = snow.positions(layer._flakes)
        snow.advance(layer._flakes, dt, w, h, rng)
        reg = QRegion()
        for r in snow.dirty_rects(old, layer._flakes):
            reg += r
        layer.repaint(reg)
        if i >= WARM:
            ms.append((time.perf_counter() - t0) * 1000)
    cpu = time.process_time() - cpu0
    ms.sort()
    mean = statistics.fmean(ms)
    return {'size': f'{w}x{h}', 'flakes': len(layer._flakes), 'ticks': len(ms),
            'mean_ms': round(mean, 3), 'p95_ms': round(ms[int(len(ms) * 0.95) - 1], 3),
            'max_ms': round(ms[-1], 3),
            'cpu_share_at_15fps_pct': round(mean / snow.TICK_MS * 100, 2),
            'process_cpu_s': round(cpu, 2)}


def main():
    from PyQt6.QtCore import PYQT_VERSION_STR, qVersion
    from PyQt6.QtWidgets import QApplication
    app = QApplication([])
    sizes = [(int(sys.argv[1]), int(sys.argv[2]))] if len(sys.argv) == 3 \
        else [(1440, 900), (1920, 1080)]
    out = {'python': platform.python_version(), 'qt': qVersion(), 'pyqt': PYQT_VERSION_STR,
           'platform': platform.system(), 'qpa': app.platformName(), 'cpu': cpu_name(),
           'results': [bench(w, h) for w, h in sizes]}
    print(json.dumps(out, indent=2))


if __name__ == '__main__':
    main()
