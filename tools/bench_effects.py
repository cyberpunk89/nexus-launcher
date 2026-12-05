"""Theme event effects cost (w-223), offscreen. Prints JSON.

- screen: effects.screen_image per cover (the worker's extra time per decode)
  at grid size (230x345) and at a hero size, as the device-pixel images
  the worker sees.
- bake: one GradientBackground base with the texture (once per size, look
  and layer), per texture, at each window size.
- paint: a full repaint of the background with the texture baked: the per
  frame cost, which should equal the plain background's.
- record (w-225): effects.record_image for Theatre's Ribbon and Tabs at each
  window size (the worker's time per newly focused game), and a full repaint
  of the background with the record shown and mid cross-fade (two cached
  draws), against the plain one.

    python tools/bench_effects.py              # 1920x1080 and 3840x2160
    python tools/bench_effects.py 2560 1440
"""

from __future__ import annotations

import json
import os
import platform
import statistics
import sys
import time
from pathlib import Path

os.environ['QT_QPA_PLATFORM'] = 'offscreen'
os.environ.pop('NEXUS_NO_MOTION', None)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

COVERS, PAINTS = 60, 40


def cpu_name() -> str:
    try:
        for line in Path('/proc/cpuinfo').read_text().splitlines():
            if line.startswith('model name'):
                return line.split(':', 1)[1].strip()
    except OSError:
        pass
    return platform.processor() or platform.machine()


def _stats(ms: list[float]) -> dict:
    ms = sorted(ms)
    return {'mean_ms': round(statistics.fmean(ms), 3),
            'p95_ms': round(ms[max(0, int(len(ms) * 0.95) - 1)], 3), 'max_ms': round(ms[-1], 3)}


def bench_screen(w: int, h: int) -> dict:
    import random
    from PyQt6.QtGui import QImage
    from nexus.gui import effects
    data = random.Random(1).randbytes(w * h * 3)
    img = QImage(data, w, h, w * 3, QImage.Format.Format_RGB888).convertToFormat(
        QImage.Format.Format_RGB32)
    ms = []
    for _ in range(COVERS):
        t0 = time.perf_counter()
        effects.screen_image(img, 0.25)
        ms.append((time.perf_counter() - t0) * 1000)
    return {'size': f'{w}x{h}', **_stats(ms)}


def bench_background(w: int, h: int) -> dict:
    from PyQt6.QtWidgets import QApplication
    from nexus.gui import theme
    from nexus.gui.widgets import GradientBackground
    theme.apply_appearance(dict(theme.APPEARANCE_DEFAULT))
    bg = GradientBackground()
    bg.resize(w, h)
    bg.show()
    QApplication.processEvents()
    out = {'size': f'{w}x{h}', 'bake_ms': {}}

    def paints() -> dict:
        ms = []
        for _ in range(PAINTS):
            t0 = time.perf_counter()
            bg.repaint()
            ms.append((time.perf_counter() - t0) * 1000)
        return _stats(ms)

    bg.set_layer(None)
    bg.repaint()
    out['paint_plain'] = paints()
    for preset in ('grain', 'dots', 'tint'):
        bg._bases.clear()
        bg._base = None
        bg.set_layer((preset, 'full'))
        t0 = time.perf_counter()
        bg.repaint()                                  # this paint bakes the base
        out['bake_ms'][preset] = round((time.perf_counter() - t0) * 1000, 2)
    out['paint_textured'] = paints()                 # 'tint' baked: per-frame cost
    bg.close()
    return out


def _art(w: int, h: int):
    """A stand-in cover: soft blobs (noise would be all grooves)."""
    from PyQt6.QtGui import QColor, QImage, QPainter, QRadialGradient
    img = QImage(w, h, QImage.Format.Format_RGB32)
    img.fill(QColor('#30405a'))
    pt = QPainter(img)
    for cx, cy, r, c in ((0.3, 0.35, 0.5, '#f0d090'), (0.75, 0.6, 0.4, '#a03020'),
                         (0.5, 0.9, 0.3, '#101018')):
        g = QRadialGradient(cx * w, cy * h, r * max(w, h))
        g.setColorAt(0, QColor(c))
        g.setColorAt(1, QColor(0, 0, 0, 0))
        pt.fillRect(img.rect(), g)
    pt.end()
    return img


def bench_record(w: int, h: int) -> dict:
    from PyQt6.QtWidgets import QApplication
    from nexus.gui import effects, theme
    from nexus.gui.widgets import GradientBackground
    theme.apply_appearance(dict(theme.APPEARANCE_DEFAULT))
    art = _art(1920, 620)
    out = {'size': f'{w}x{h}', 'render_ms': {}}
    imgs = {}
    for mode in ('ribbon', 'tabs'):
        rect = effects.record_place(mode, w, h, h - 56)
        crop = min(rect.height(), h - rect.top())
        ms = []
        for _ in range(5):
            t0 = time.perf_counter()
            imgs[mode] = (effects.record_image(art, rect.width(), ('#e8692c', '#e8b23a'),
                                               '#b84a18', crop_h=crop), rect)
            ms.append((time.perf_counter() - t0) * 1000)
        out['render_ms'][mode] = _stats(ms)
    bg = GradientBackground()
    bg.resize(w, h)
    bg.show()
    QApplication.processEvents()

    def paints() -> dict:
        ms = []
        for _ in range(PAINTS):
            t0 = time.perf_counter()
            bg.repaint()
            ms.append((time.perf_counter() - t0) * 1000)
        return _stats(ms)

    bg.repaint()
    out['paint_plain'] = paints()
    bg.set_record(*imgs['ribbon'], 0)
    out['paint_record'] = paints()
    bg.set_record(*imgs['tabs'], 300)
    bg._rec_anim.stop()
    bg._rec_step(0.5)                               # mid cross-fade: both drawn
    out['paint_fading'] = paints()
    bg.close()
    return out


def main():
    from PyQt6.QtCore import PYQT_VERSION_STR, qVersion
    from PyQt6.QtWidgets import QApplication
    app = QApplication([])
    sizes = [(int(sys.argv[1]), int(sys.argv[2]))] if len(sys.argv) == 3 \
        else [(1920, 1080), (3840, 2160)]
    out = {'python': platform.python_version(), 'qt': qVersion(), 'pyqt': PYQT_VERSION_STR,
           'platform': platform.system(), 'qpa': app.platformName(), 'cpu': cpu_name(),
           'screen_per_cover': [bench_screen(230, 345), bench_screen(460, 690),
                                bench_screen(1280, 400)],
           'background': [bench_background(w, h) for w, h in sizes],
           'record': [bench_record(w, h) for w, h in sizes]}
    print(json.dumps(out, indent=2))


if __name__ == '__main__':
    main()
